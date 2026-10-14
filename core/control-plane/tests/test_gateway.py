from __future__ import annotations

import asyncio
import threading
import time
import uuid
from datetime import UTC, datetime

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from starlette.websockets import WebSocketDisconnect

from control_plane.app import create_app
from control_plane.gateway import NodeGateway
from control_plane.models import (
    Command,
    CommandOutbox,
    InboundInstance,
    Node,
    TrafficCounter,
)
from control_plane.services import CoreService, token_hash

from .helpers import capability_payload, seeded_service, validate_control_message


def _envelope(node_id: str, message_type: str, payload: dict) -> dict:
    return {
        "schema_version": "1.0",
        "api_version": "1.0",
        "type": message_type,
        "message_id": str(uuid.uuid4()),
        "node_id": node_id,
        "timestamp": datetime.now(UTC).isoformat().replace("+00:00", "Z"),
        "payload": payload,
    }


def test_replaced_websocket_cannot_mark_current_connection_offline() -> None:
    class FakeSocket:
        def __init__(self) -> None:
            self.closed = False

        async def close(self, **_kwargs) -> None:
            self.closed = True

    async def check() -> None:
        gateway = NodeGateway()
        first = FakeSocket()
        current = FakeSocket()
        await gateway.connect("8", first)  # type: ignore[arg-type]
        await gateway.connect("8", current)  # type: ignore[arg-type]
        assert first.closed
        assert not await gateway.disconnect("8", first)  # type: ignore[arg-type]
        assert gateway.is_connected("8")
        assert await gateway.disconnect("8", current)  # type: ignore[arg-type]
        assert not gateway.is_connected("8")

    asyncio.run(check())


def test_gateway_treats_closed_socket_as_unsent() -> None:
    class ClosedSocket:
        async def send_json(self, _message) -> None:
            raise WebSocketDisconnect(code=1006)

    async def check() -> None:
        gateway = NodeGateway()
        await gateway.connect("8", ClosedSocket())  # type: ignore[arg-type]
        assert not await gateway.send("8", {"type": "command"})

    asyncio.run(check())


def test_node_initiated_stream_negotiates_and_persists_capabilities(
    engine, settings, monkeypatch
) -> None:
    completed = threading.Event()
    original = CoreService.update_capabilities

    def record_capabilities(self, node_id, payload) -> None:
        original(self, node_id, payload)
        completed.set()

    monkeypatch.setattr(CoreService, "update_capabilities", record_capabilities)
    app = create_app(settings, engine=engine)
    closing = threading.Event()
    disconnected = threading.Event()
    session_class = app.state.session_factory.class_
    original_commit = session_class.commit

    def record_disconnect_commit(session):
        is_disconnect = closing.is_set() and any(
            isinstance(value, Node) and value.connected is False
            for value in session.identity_map.values()
        )
        original_commit(session)
        if is_disconnect:
            disconnected.set()

    monkeypatch.setattr(session_class, "commit", record_disconnect_commit)
    with TestClient(app) as client:
        response = client.post(
            "/api/v1/nodes",
            json={"name": "test-node"},
            headers={"X-Admin-Key": "synthetic-admin-key"},
        )
        assert response.status_code == 201
        node = response.json()
        with client.websocket_connect(
            "/control/v1/stream", headers={"x-balagan-node-id": str(node["id"])}
        ) as websocket:
            websocket.send_json(
                _envelope(
                    node["id"],
                    "hello",
                    {
                        "node_agent_version": "0.1.0",
                        "supported_api_versions": ["1.0"],
                        "preferred_api_version": "1.0",
                        "last_applied_revision": 0,
                    },
                )
            )
            hello_ack = websocket.receive_json()
            assert hello_ack["type"] == "hello_ack"
            assert hello_ack["payload"]["selected_api_version"] == "1.0"
            validate_control_message(hello_ack)
            websocket.send_json(
                _envelope(
                    node["id"],
                    "capability_report",
                    capability_payload("test-xhttp"),
                )
            )
            assert completed.wait(timeout=2)
            # Keep the TestClient portal alive until the async disconnect's
            # database commit finishes; context exit otherwise cancels it.
            closing.set()
            websocket.close()
            assert disconnected.wait(timeout=2)

    deadline = time.monotonic() + 2
    while True:
        with app.state.session_factory() as session:
            stored_node = session.get(Node, node["id"])
            inbound = session.scalar(
                select(InboundInstance).where(InboundInstance.node_id == node["id"])
            )
            disconnected = stored_node is not None and stored_node.connected is False
        if disconnected or time.monotonic() >= deadline:
            break
        time.sleep(0.01)
    assert disconnected
    assert inbound is not None and inbound.instance_id == "test-xhttp"


def test_stream_rejects_missing_verified_identity(engine, settings) -> None:
    app = create_app(settings, engine=engine)
    with TestClient(app) as client:
        with pytest.raises(WebSocketDisconnect) as error:
            with client.websocket_connect("/control/v1/stream"):
                raise AssertionError("connection without identity was accepted")
        assert error.value.code == 1008


def test_result_ack_follows_durable_commit(engine, settings, session_factory) -> None:
    service, node_id, session = seeded_service(session_factory, "test-xhttp")
    service.create_user()
    command = session.scalar(select(Command))
    assert command is not None
    command_id = command.id
    session.close()

    app = create_app(settings, engine=engine)
    with TestClient(app) as client:
        with client.websocket_connect(
            "/control/v1/stream", headers={"x-balagan-node-id": str(node_id)}
        ) as websocket:
            websocket.send_json(
                _envelope(
                    node_id,
                    "hello",
                    {
                        "supported_api_versions": ["1.0"],
                        "last_applied_revision": 0,
                        "features": ["result_ack.v1"],
                    },
                )
            )
            hello_ack = websocket.receive_json()
            assert "result_ack.v1" in hello_ack["payload"]["enabled_features"]
            assert websocket.receive_json()["type"] == "command"
            result = _envelope(
                node_id,
                "command_result",
                {
                    "command_id": command_id,
                    "status": "succeeded",
                    "desired_revision": command.desired_revision,
                    "applied_revision": command.desired_revision,
                    "effects": [],
                    "client_configs": [],
                },
            )
            websocket.send_json(result)
            ack = websocket.receive_json()
            validate_control_message(ack)
            assert ack["type"] == "result_ack"
            assert ack["payload"] == {
                "result_message_id": result["message_id"],
                "command_id": command_id,
            }
            with app.state.session_factory() as verify:
                assert verify.get(Command, command_id).status == "succeeded"
                outbox = verify.scalar(
                    select(CommandOutbox).where(CommandOutbox.command_id == command_id)
                )
                assert outbox is not None and outbox.status == "completed"
            websocket.send_json(result)
            assert websocket.receive_json()["type"] == "result_ack"


def test_admin_api_rejects_missing_key(engine, settings) -> None:
    app = create_app(settings, engine=engine)
    with TestClient(app) as client:
        response = client.post("/api/v1/nodes", json={"name": "test-node"})
    assert response.status_code == 403


def test_stream_accepts_traffic_report(engine, settings, monkeypatch) -> None:
    completed = threading.Event()
    original = CoreService.update_traffic_report

    def record_traffic(self, node_id, payload) -> None:
        original(self, node_id, payload)
        completed.set()

    monkeypatch.setattr(CoreService, "update_traffic_report", record_traffic)
    app = create_app(settings, engine=engine)
    with TestClient(app) as client:
        node = client.post(
            "/api/v1/nodes",
            json={"name": "traffic-node"},
            headers={"X-Admin-Key": "synthetic-admin-key"},
        ).json()
        user = client.post(
            "/api/v1/users",
            json={},
            headers={"X-Admin-Key": "synthetic-admin-key"},
        ).json()
        with client.websocket_connect(
            "/control/v1/stream", headers={"x-balagan-node-id": str(node["id"])}
        ) as websocket:
            websocket.send_json(
                _envelope(
                    node["id"],
                    "hello",
                    {
                        "node_agent_version": "0.1.0",
                        "supported_api_versions": ["1.0"],
                        "preferred_api_version": "1.0",
                        "last_applied_revision": 0,
                    },
                )
            )
            websocket.receive_json()
            websocket.send_json(
                _envelope(
                    node["id"],
                    "capability_report",
                    capability_payload("traffic-xhttp"),
                )
            )
            websocket.send_json(
                _envelope(
                    node["id"],
                    "traffic_report",
                    {
                        "sequence": 1,
                        "counter_epoch": "00000000-0000-4000-8000-000000000099",
                        "samples": [
                            {
                                "inbound_instance_id": "traffic-xhttp",
                                "user_id": user["user_id"],
                                "upload_bytes": 10,
                                "download_bytes": 20,
                            }
                        ],
                    },
                )
            )
            assert completed.wait(timeout=2)

    with app.state.session_factory() as session:
        counter = session.query(TrafficCounter).one()
        assert (counter.upload_bytes, counter.download_bytes) == (10, 20)


def test_device_admission_does_not_wait_for_slow_capability_report(
    engine, settings, monkeypatch
) -> None:
    settings = settings.model_copy(
        update={"subscription_replica_node_name": "msk1"}
    )
    started = threading.Event()
    release = threading.Event()
    original = CoreService.update_capabilities

    def slow_capabilities(self, node_id, payload) -> None:
        started.set()
        assert release.wait(timeout=3)
        original(self, node_id, payload)

    monkeypatch.setattr(CoreService, "update_capabilities", slow_capabilities)
    app = create_app(settings, engine=engine)
    with TestClient(app) as client:
        node = client.post(
            "/api/v1/nodes",
            json={"name": "msk1"},
            headers={"X-Admin-Key": "synthetic-admin-key"},
        ).json()
        user = client.post(
            "/api/v1/users",
            json={},
            headers={"X-Admin-Key": "synthetic-admin-key"},
        ).json()
        raw_token = user["subscription_token"]
        assert raw_token
        with client.websocket_connect(
            "/control/v1/stream", headers={"x-balagan-node-id": str(node["id"])}
        ) as websocket:
            websocket.send_json(
                _envelope(
                    node["id"],
                    "hello",
                    {
                        "node_agent_version": "0.1.0",
                        "supported_api_versions": ["1.0"],
                        "preferred_api_version": "1.0",
                        "last_applied_revision": 0,
                    },
                )
            )
            websocket.receive_json()
            websocket.send_json(
                _envelope(node["id"], "capability_report", capability_payload())
            )
            assert started.wait(timeout=1)
            sent_at = time.monotonic()
            try:
                websocket.send_json(
                    _envelope(
                        node["id"],
                        "subscription.access_request",
                        {"token_hash": token_hash(raw_token), "hwid": "device-a"},
                    )
                )
                response = websocket.receive_json()
                assert response["payload"]["decision"] == "allowed"
                assert time.monotonic() - sent_at < 2
            finally:
                release.set()


def test_slow_node_report_does_not_block_health(engine, settings, monkeypatch) -> None:
    started = threading.Event()
    release = threading.Event()

    def slow_report(self, node_id, report_type, payload) -> None:
        started.set()
        assert release.wait(timeout=2)

    monkeypatch.setattr(CoreService, "update_node_report", slow_report)
    app = create_app(settings, engine=engine)
    with TestClient(app) as client:
        node = client.post(
            "/api/v1/nodes",
            json={"name": "slow-node"},
            headers={"X-Admin-Key": "synthetic-admin-key"},
        ).json()
        with client.websocket_connect(
            "/control/v1/stream", headers={"x-balagan-node-id": str(node["id"])}
        ) as websocket:
            websocket.send_json(
                _envelope(
                    node["id"],
                    "hello",
                    {"supported_api_versions": ["1.0"], "last_applied_revision": 0},
                )
            )
            websocket.receive_json()
            timer = threading.Timer(0.5, release.set)
            timer.start()
            try:
                websocket.send_json(_envelope(node["id"], "heartbeat", {"sequence": 1}))
                assert started.wait(timeout=1)
                before = time.monotonic()
                assert client.get("/health").status_code == 200
                assert time.monotonic() - before < 0.2
            finally:
                release.set()
                timer.cancel()

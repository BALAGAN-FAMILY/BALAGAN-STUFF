from __future__ import annotations

import threading
import time
import uuid
from datetime import UTC, datetime

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from starlette.websockets import WebSocketDisconnect

from control_plane.app import create_app
from control_plane.models import InboundInstance, Node, TrafficCounter
from control_plane.services import CoreService, token_hash

from .helpers import capability_payload, validate_control_message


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

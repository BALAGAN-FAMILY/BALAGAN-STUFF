from __future__ import annotations

import uuid
from datetime import UTC, datetime

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from starlette.websockets import WebSocketDisconnect

from control_plane.app import create_app
from control_plane.models import InboundInstance, Node, TrafficCounter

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
    engine, settings
) -> None:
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

    with app.state.session_factory() as session:
        stored_node = session.get(Node, node["id"])
        inbound = session.scalar(
            select(InboundInstance).where(InboundInstance.node_id == node["id"])
        )
        assert stored_node is not None and stored_node.connected is False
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


def test_stream_accepts_traffic_report(engine, settings) -> None:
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

    with app.state.session_factory() as session:
        counter = session.query(TrafficCounter).one()
        assert (counter.upload_bytes, counter.download_bytes) == (10, 20)

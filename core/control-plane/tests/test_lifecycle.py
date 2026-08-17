from __future__ import annotations

import hashlib
from datetime import timedelta

from fastapi.testclient import TestClient
from sqlalchemy import select

from control_plane.app import create_app
from control_plane.models import ClientConfig, Command, UserAssignment, utcnow

from .helpers import capability_payload, seeded_service, validate_control_message


def _result(command: Command, effects: list[dict], configs: list[dict], status: str):
    return {
        "command_id": command.id,
        "status": status,
        "desired_revision": command.desired_revision,
        "applied_revision": command.desired_revision if status == "succeeded" else None,
        "started_at": "2026-08-18T00:00:00Z",
        "finished_at": "2026-08-18T00:00:01Z",
        "effects": effects,
        "client_configs": configs,
        "error": None,
    }


def test_all_inbound_fanout_and_partial_subscription(session_factory) -> None:
    service, node_id, session = seeded_service(
        session_factory, "test-xhttp", "test-grpc"
    )
    second_node = service.register_node("test-node-2")
    service.update_capabilities(second_node.id, capability_payload("test-node-2-xhttp"))
    user, raw_token = service.create_user()
    assignments = session.scalars(
        select(UserAssignment).where(UserAssignment.user_id == user.id)
    ).all()
    command = session.scalar(
        select(Command).where(Command.user_id == user.id, Command.node_id == node_id)
    )
    assert command is not None
    validate_control_message(command.payload)
    assert len(assignments) == 3
    assert (
        len(session.scalars(select(Command).where(Command.user_id == user.id)).all())
        == 2
    )
    assert command.payload["payload"]["target_inbound_instance_ids"] == [
        "test-grpc",
        "test-xhttp",
    ]

    uri = "vless://00000000-0000-4000-8000-000000000001@vpn.example:443"
    content_hash = f"sha256:{hashlib.sha256(uri.encode()).hexdigest()}"
    service.apply_command_result(
        node_id,
        _result(
            command,
            [
                {"inbound_instance_id": "test-xhttp", "status": "applied"},
                {"inbound_instance_id": "test-grpc", "status": "retrying"},
            ],
            [
                {
                    "inbound_instance_id": "test-xhttp",
                    "config_type": "uri",
                    "media_type": "text/uri-list",
                    "content": uri,
                    "content_hash": content_hash,
                }
            ],
            "retrying",
        ),
    )
    returned_user, contents = service.subscription_contents(raw_token)
    assert returned_user.id == user.id
    assert contents == [uri]
    stored_config = session.scalar(select(ClientConfig))
    assert stored_config is not None
    assert stored_config.content.startswith("fernet:v1:")
    assert uri not in stored_config.content


def test_suspend_keeps_stable_configs_and_enable_keeps_identity(
    session_factory,
) -> None:
    service, node_id, session = seeded_service(session_factory, "test-xhttp")
    user, raw_token = service.create_user()
    command = session.scalar(select(Command).where(Command.user_id == user.id))
    assert command is not None
    uri = "vless://00000000-0000-4000-8000-000000000001@vpn.example:443"
    service.apply_command_result(
        node_id,
        _result(
            command,
            [{"inbound_instance_id": "test-xhttp", "status": "applied"}],
            [
                {
                    "inbound_instance_id": "test-xhttp",
                    "config_type": "uri",
                    "media_type": "text/uri-list",
                    "content": uri,
                    "content_hash": (
                        f"sha256:{hashlib.sha256(uri.encode()).hexdigest()}"
                    ),
                }
            ],
            "succeeded",
        ),
    )

    original_id = user.id
    original_generation = user.generation
    service.suspend_user(user.id)
    suspended, suspended_contents = service.subscription_contents(raw_token)
    assert suspended.status == "suspended"
    assert suspended_contents == [uri]
    service.enable_user(user.id)
    assert user.id == original_id
    assert user.generation == original_generation
    assert service.subscription_contents(raw_token)[1] == [uri]


def test_retention_delete_revokes_subscription_with_410(
    session_factory, settings, engine
) -> None:
    service, node_id, session = seeded_service(session_factory, "test-xhttp")
    user, raw_token = service.create_user()
    service.suspend_user(user.id, now=utcnow() - timedelta(days=31))
    assert service.mark_due_users_deleting() == 1
    delete_command = session.scalars(
        select(Command)
        .where(Command.user_id == user.id, Command.command_type == "user.delete")
        .order_by(Command.created_at.desc())
    ).first()
    assert delete_command is not None
    service.apply_command_result(
        node_id,
        _result(
            delete_command,
            [{"inbound_instance_id": "test-xhttp", "status": "deleted"}],
            [],
            "succeeded",
        ),
    )
    assert user.status == "deleted"

    app = create_app(settings, engine=engine)
    with TestClient(app) as client:
        response = client.get(f"/subscriptions/{raw_token}")
    assert response.status_code == 410

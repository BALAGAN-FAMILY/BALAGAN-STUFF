from __future__ import annotations

import hashlib
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from control_plane.app import create_app
from control_plane.models import (
    ClientConfig,
    Command,
    InboundInstance,
    Subscription,
    UserAssignment,
    utcnow,
)
from control_plane.services import InvalidTransition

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


def test_operator_order_id_survives_capability_refresh(session_factory) -> None:
    service, node_id, session = seeded_service(
        session_factory, "test-xhttp", "test-grpc"
    )
    inbound = session.scalar(
        select(InboundInstance).where(InboundInstance.instance_id == "test-grpc")
    )
    assert inbound is not None
    inbound.order_id = 100
    session.commit()

    service.update_capabilities(
        node_id,
        capability_payload("test-xhttp", "test-grpc"),
    )

    refreshed = session.scalar(
        select(InboundInstance).where(InboundInstance.instance_id == "test-grpc")
    )
    assert refreshed is not None
    assert refreshed.order_id == 100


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


def test_standard_tier_never_provisions_or_publishes_cdn(session_factory) -> None:
    service, _, session = seeded_service(
        session_factory, "nl-xhttp-direct", "nl-xhttp-cdn"
    )
    inbounds = {
        item.instance_id: item
        for item in session.scalars(select(InboundInstance)).all()
    }
    inbounds["nl-xhttp-direct"].profile = "xhttp-direct"
    inbounds["nl-xhttp-cdn"].profile = "xhttp-cdn"
    session.commit()

    user, _ = service.create_user(access_tier="standard")
    command = session.scalar(select(Command).where(Command.user_id == user.id))
    assignments = session.scalars(
        select(UserAssignment).where(UserAssignment.user_id == user.id)
    ).all()

    assert command is not None
    assert command.payload["payload"]["target_inbound_instance_ids"] == [
        "nl-xhttp-direct"
    ]
    assert len(assignments) == 1


def test_downgrade_removes_cdn_assignment_and_keeps_regular_profiles(
    session_factory,
) -> None:
    service, _, session = seeded_service(
        session_factory, "nl-xhttp-direct", "nl-xhttp-cdn"
    )
    inbounds = {
        item.instance_id: item
        for item in session.scalars(select(InboundInstance)).all()
    }
    inbounds["nl-xhttp-direct"].profile = "xhttp-direct"
    inbounds["nl-xhttp-cdn"].profile = "xhttp-cdn"
    session.commit()
    user, _ = service.create_user(
        expires_at=utcnow() + timedelta(days=30), access_tier="regions"
    )

    service.set_entitlement(
        user.id,
        expires_at=utcnow() + timedelta(days=60),
        access_tier="standard",
    )

    commands = session.scalars(
        select(Command)
        .where(Command.user_id == user.id)
        .order_by(Command.created_at.desc(), Command.id.desc())
    ).all()
    targeted = {
        command.command_type: command.payload["payload"]["target_inbound_instance_ids"]
        for command in commands[:2]
    }
    assert targeted == {
        "user.upsert": ["nl-xhttp-direct"],
        "user.delete": ["nl-xhttp-cdn"],
    }
    delete_command = next(
        command for command in commands[:2] if command.command_type == "user.delete"
    )
    assert delete_command.payload["payload"]["tombstone_generation"] is False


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


def test_refresh_configs_queues_idempotent_upsert_for_active_user(
    session_factory,
) -> None:
    service, _, session = seeded_service(session_factory, "test-xhttp", "test-grpc")
    user, _ = service.create_user(expires_at=utcnow() + timedelta(days=30))
    initial_commands = len(
        session.scalars(select(Command).where(Command.user_id == user.id)).all()
    )

    refreshed = service.refresh_user_configs(user.id)

    commands = session.scalars(
        select(Command)
        .where(Command.user_id == user.id)
        .order_by(Command.created_at.desc())
    ).all()
    assert refreshed.id == user.id
    assert len(commands) == initial_commands + 1
    assert commands[0].command_type == "user.upsert"
    assert commands[0].payload["payload"]["target_inbound_instance_ids"] == [
        "test-grpc",
        "test-xhttp",
    ]
    assert commands[0].payload["payload"]["user"]["user_id"] == user.id


def test_refresh_configs_rejects_suspended_user(session_factory) -> None:
    service, _, _ = seeded_service(session_factory, "test-xhttp")
    user, _ = service.create_user()
    service.suspend_user(user.id)

    with pytest.raises(InvalidTransition, match="only active"):
        service.refresh_user_configs(user.id)


def test_refresh_configs_admin_api(settings, engine) -> None:
    app = create_app(settings, engine=engine)
    headers = {"X-Admin-Key": "synthetic-admin-key"}
    with TestClient(app) as client:
        created = client.post("/api/v1/users", headers=headers, json={"labels": {}})
        user_id = created.json()["user_id"]
        refreshed = client.post(
            f"/api/v1/users/{user_id}/refresh-configs", headers=headers
        )
        suspended = client.post(f"/api/v1/users/{user_id}/suspend", headers=headers)
        rejected = client.post(
            f"/api/v1/users/{user_id}/refresh-configs", headers=headers
        )

    assert refreshed.status_code == 200
    assert refreshed.json()["user_id"] == user_id
    assert suspended.status_code == 200
    assert rejected.status_code == 409


def test_bulk_refresh_queues_only_active_users(session_factory) -> None:
    service, _, session = seeded_service(session_factory, "test-xhttp")
    active, _ = service.create_user()
    suspended, _ = service.create_user()
    service.suspend_user(suspended.id)
    before = len(session.scalars(select(Command)).all())

    queued_users = service.refresh_active_user_configs()

    latest = session.scalars(
        select(Command)
        .where(Command.command_type == "user.upsert")
        .order_by(Command.created_at.desc(), Command.id.desc())
    ).first()
    assert queued_users == 1
    assert len(session.scalars(select(Command)).all()) == before + 1
    assert latest is not None
    assert latest.user_id == active.id


def test_bulk_refresh_admin_api(settings, engine) -> None:
    app = create_app(settings, engine=engine)
    headers = {"X-Admin-Key": "synthetic-admin-key"}
    with TestClient(app) as client:
        client.post("/api/v1/users", headers=headers, json={"labels": {}})
        response = client.post(
            "/api/v1/maintenance/refresh-active-configs", headers=headers
        )

    assert response.status_code == 200
    assert response.json() == {"queued_users": 1}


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
    assert delete_command.payload["payload"]["tombstone_generation"] is True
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
        response = client.get(
            f"/subscriptions/{raw_token}", headers={"X-HWID": "test-device"}
        )
    assert response.status_code == 410


def test_entitlement_expiry_is_durable_and_automatically_suspends(
    session_factory,
) -> None:
    service, _, session = seeded_service(session_factory, "test-xhttp")
    expiry = utcnow() + timedelta(days=30)
    user, _ = service.create_user(expires_at=expiry)
    session.expire_all()
    stored = session.get(Subscription, user.id)
    assert stored is not None
    assert stored.expires_at is not None
    assert stored.expires_at.replace(tzinfo=UTC) == expiry

    assert service.suspend_expired_users(now=expiry - timedelta(seconds=1)) == 0
    assert service.suspend_expired_users(now=expiry) == 1
    assert stored.status == "suspended"
    assert stored.deletion_due_at == expiry + timedelta(days=30)


def test_paid_renewal_reuses_identity_and_updates_all_inbounds(session_factory) -> None:
    service, _, session = seeded_service(session_factory, "test-xhttp", "test-grpc")
    first_expiry = utcnow() + timedelta(days=30)
    user, _ = service.create_user(expires_at=first_expiry)
    original_id = user.id
    original_generation = user.generation
    service.suspend_user(user.id)

    renewed_expiry = utcnow() + timedelta(days=90)
    renewed = service.set_entitlement(
        user.id,
        expires_at=renewed_expiry,
        labels={"order_id": "synthetic-order"},
    )
    assert renewed.id == original_id
    assert renewed.generation == original_generation
    assert renewed.status == "active"
    assert renewed.expires_at == renewed_expiry
    assert renewed.suspended_at is None
    assert renewed.deletion_due_at is None

    command = session.scalars(
        select(Command)
        .where(Command.user_id == user.id, Command.command_type == "user.upsert")
        .order_by(Command.created_at.desc())
    ).first()
    assert command is not None
    assert command.payload["payload"]["user"]["expires_at"] == (
        renewed_expiry.astimezone(UTC).isoformat().replace("+00:00", "Z")
    )
    assert command.payload["payload"]["target_inbound_instance_ids"] == [
        "test-grpc",
        "test-xhttp",
    ]


def test_entitlement_rejects_naive_or_past_expiry(session_factory) -> None:
    service, _, _ = seeded_service(session_factory, "test-xhttp")
    user, _ = service.create_user()
    with pytest.raises(InvalidTransition, match="timezone"):
        service.set_entitlement(user.id, expires_at=utcnow().replace(tzinfo=None))
    with pytest.raises(InvalidTransition, match="future"):
        service.set_entitlement(user.id, expires_at=utcnow() - timedelta(seconds=1))


def test_entitlement_api_updates_expiry_idempotently(settings, engine) -> None:
    app = create_app(settings, engine=engine)
    headers = {"X-Admin-Key": "synthetic-admin-key"}
    initial_expiry = utcnow() + timedelta(days=30)
    renewed_expiry = utcnow() + timedelta(days=120)
    with TestClient(app) as client:
        created = client.post(
            "/api/v1/users",
            headers=headers,
            json={"expires_at": initial_expiry.isoformat(), "labels": {}},
        )
        assert created.status_code == 201
        user_id = created.json()["user_id"]
        returned_initial = datetime.fromisoformat(
            created.json()["expires_at"].replace("Z", "+00:00")
        )
        assert returned_initial == initial_expiry

        payload = {
            "expires_at": renewed_expiry.isoformat(),
            "labels": {"order_id": "synthetic-order"},
        }
        first = client.put(
            f"/api/v1/users/{user_id}/entitlement", headers=headers, json=payload
        )
        repeated = client.put(
            f"/api/v1/users/{user_id}/entitlement", headers=headers, json=payload
        )
    assert first.status_code == 200
    assert repeated.status_code == 200
    assert first.json()["user_id"] == repeated.json()["user_id"] == user_id
    returned_renewed = datetime.fromisoformat(
        first.json()["expires_at"].replace("Z", "+00:00")
    )
    assert returned_renewed == renewed_expiry


def test_create_user_idempotency_returns_same_identity_and_token(
    settings, engine
) -> None:
    app = create_app(settings, engine=engine)
    headers = {
        "X-Admin-Key": "synthetic-admin-key",
        "Idempotency-Key": "order-00000001",
    }
    expiry = utcnow() + timedelta(days=30)
    with TestClient(app) as client:
        first = client.post(
            "/api/v1/subscriptions",
            headers=headers,
            json={"expires_at": expiry.isoformat(), "labels": {}},
        )
        repeated = client.post(
            "/api/v1/users",
            headers=headers,
            json={"expires_at": expiry.isoformat(), "labels": {}},
        )
    assert first.status_code == repeated.status_code == 201
    assert first.json()["user_id"] == repeated.json()["user_id"]
    assert first.json()["subscription_token"] == repeated.json()["subscription_token"]


def test_same_telegram_account_owns_multiple_subscriptions(settings, engine) -> None:
    app = create_app(settings, engine=engine)
    headers = {"X-Admin-Key": "synthetic-admin-key"}
    expiry = utcnow() + timedelta(days=30)
    with TestClient(app) as client:
        first = client.post(
            "/api/v1/users",
            headers={**headers, "Idempotency-Key": "billing-order-0001"},
            json={"telegram_id": 7_500_000_001, "expires_at": expiry.isoformat()},
        )
        second = client.post(
            "/api/v1/subscriptions",
            headers={**headers, "Idempotency-Key": "billing-order-0002"},
            json={"telegram_id": 7_500_000_001, "expires_at": expiry.isoformat()},
        )

    assert first.status_code == second.status_code == 201
    assert first.json()["account_id"] == second.json()["account_id"]
    assert first.json()["subscription_id"] != second.json()["subscription_id"]
    assert first.json()["subscription_token"] != second.json()["subscription_token"]

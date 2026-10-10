from __future__ import annotations

import hashlib

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from control_plane.app import create_app
from control_plane.crypto import ConfigCipher
from control_plane.models import (
    ClientConfig,
    Command,
    NodeReport,
    SubscriptionToken,
    UserAssignment,
)
from control_plane.refresh_jobs import (
    create_refresh_job,
    get_refresh_job,
    process_one_refresh_job,
)
from control_plane.services import InvalidTransition, NotFound
from control_plane.subscription_replica import reconcile_subscriptions

from .helpers import TEST_FERNET_KEY, seeded_service


def test_admin_scope_is_personal_active_only_and_job_resumes(session_factory) -> None:
    service, _, session = seeded_service(session_factory, "test-xhttp")
    first, _ = service.create_user(telegram_id=111)
    second, _ = service.create_user(telegram_id=111)
    other, _ = service.create_user(telegram_id=222)
    family, _ = service.create_user(
        kind="family", family_label="mama", family_owner_telegram_id=111
    )
    suspended, _ = service.create_user(telegram_id=111)
    service.suspend_user(suspended.id)
    before = len(session.scalars(select(Command)).all())

    job = create_refresh_job(
        session,
        scope="admins",
        actor_telegram_id=111,
        admin_telegram_ids=[111],
    )
    assert job.target_subscription_ids == [first.id, second.id]
    with pytest.raises(InvalidTransition, match="already running"):
        create_refresh_job(
            session, scope="all", actor_telegram_id=111, admin_telegram_ids=[]
        )

    with session_factory() as resumed:
        assert process_one_refresh_job(
            resumed,
            public_url="https://core.example",
            config_cipher=ConfigCipher(TEST_FERNET_KEY),
            command_deadline_seconds=3600,
        )
        saved = get_refresh_job(resumed, job.id)
        assert saved.status == "running"
        assert saved.next_index == 1
    with session_factory() as resumed:
        assert process_one_refresh_job(
            resumed,
            public_url="https://core.example",
            config_cipher=ConfigCipher(TEST_FERNET_KEY),
            command_deadline_seconds=3600,
        )
        saved = get_refresh_job(resumed, job.id)
        assert saved.status == "waiting_nodes"
        assert saved.active_slot is True
    assert len(session.scalars(select(Command)).all()) == before + 2

    with session_factory() as resumed:
        commands = list(
            resumed.scalars(
                select(Command).where(
                    Command.id.in_(get_refresh_job(resumed, job.id).command_ids)
                )
            )
        )
        commands[0].status = "succeeded"
        resumed.commit()
        process_one_refresh_job(
            resumed,
            public_url="https://core.example",
            config_cipher=ConfigCipher(TEST_FERNET_KEY),
            command_deadline_seconds=3600,
        )
        assert get_refresh_job(resumed, job.id).status == "waiting_nodes"
        assert get_refresh_job(resumed, job.id).node_succeeded == 1
        commands[1].status = "succeeded"
        resumed.commit()
        process_one_refresh_job(
            resumed,
            public_url="https://core.example",
            config_cipher=ConfigCipher(TEST_FERNET_KEY),
            command_deadline_seconds=3600,
        )
        assert get_refresh_job(resumed, job.id).status == "complete"
        assert get_refresh_job(resumed, job.id).active_slot is None

    all_job = create_refresh_job(
        session, scope="all", actor_telegram_id=111, admin_telegram_ids=[]
    )
    assert all_job.target_subscription_ids == [first.id, second.id, other.id, family.id]
    with pytest.raises(NotFound):
        get_refresh_job(session, 99999)
    session.close()


def test_status_change_after_snapshot_is_skipped(session_factory) -> None:
    service, _, session = seeded_service(session_factory, "test-xhttp")
    user, _ = service.create_user(telegram_id=111)
    job = create_refresh_job(
        session, scope="all", actor_telegram_id=111, admin_telegram_ids=[]
    )
    service.suspend_user(user.id)
    with session_factory() as resumed:
        assert process_one_refresh_job(
            resumed,
            public_url="https://core.example",
            config_cipher=ConfigCipher(TEST_FERNET_KEY),
            command_deadline_seconds=3600,
        )
        saved = get_refresh_job(resumed, job.id)
        assert saved.status == "complete"
        assert saved.skipped == 1
    session.close()


def test_complete_waits_for_updated_body_in_edge_manifest(
    session_factory, settings
) -> None:
    service, node_id, session = seeded_service(session_factory, "test-xhttp")
    user, _ = service.create_user(telegram_id=111)
    assignment = session.scalar(
        select(UserAssignment).where(UserAssignment.subscription_id == user.id)
    )
    assert assignment is not None
    cipher = ConfigCipher(TEST_FERNET_KEY)

    def publish(uri: str) -> None:
        for item in session.scalars(
            select(ClientConfig).where(ClientConfig.assignment_id == assignment.id)
        ):
            item.published = False
        session.add(
            ClientConfig(
                assignment_id=assignment.id,
                config_type="vless",
                media_type="text/plain",
                content=cipher.encrypt(uri),
                content_hash="sha256:" + hashlib.sha256(uri.encode()).hexdigest(),
                produced_revision=1,
                published=True,
            )
        )
        session.commit()

    replica_settings = settings.model_copy(
        update={"subscription_replica_node_name": "test-node"}
    )
    publish("vless://11111111-1111-4111-8111-111111111111@old.example:443#old")
    assert reconcile_subscriptions(session, service, replica_settings) == 1
    old_edge = session.scalar(
        select(Command).where(Command.command_type == "subscription.upsert")
    )
    assert old_edge is not None
    old_edge.status = "succeeded"
    token = session.scalar(
        select(SubscriptionToken).where(SubscriptionToken.subscription_id == user.id)
    )
    assert token is not None
    report = NodeReport(
        node_id=node_id,
        report_type="heartbeat",
        payload={
            "subscription_replica_manifest": {
                token.token_hash: old_edge.payload["payload"]["digest"]
            }
        },
    )
    session.add(report)
    session.commit()

    job = create_refresh_job(
        session, scope="all", actor_telegram_id=111, admin_telegram_ids=[]
    )
    process_one_refresh_job(
        session,
        public_url="https://core.example",
        config_cipher=cipher,
        command_deadline_seconds=3600,
        replica_settings=replica_settings,
    )
    assert job.status == "waiting_nodes"
    assert job.command_ids
    publish("vless://22222222-2222-4222-8222-222222222222@new.example:443#new")
    command = session.get(Command, job.command_ids[0])
    assert command is not None
    command.status = "succeeded"
    session.commit()
    process_one_refresh_job(
        session,
        public_url="https://core.example",
        config_cipher=cipher,
        command_deadline_seconds=3600,
        replica_settings=replica_settings,
    )
    assert job.status == "waiting_replica"
    process_one_refresh_job(
        session,
        public_url="https://core.example",
        config_cipher=cipher,
        command_deadline_seconds=3600,
        replica_settings=replica_settings,
    )
    assert job.status == "waiting_replica"

    assert reconcile_subscriptions(session, service, replica_settings) == 1
    new_edge = session.scalar(
        select(Command)
        .where(Command.command_type == "subscription.upsert")
        .order_by(Command.id.desc())
    )
    assert new_edge is not None
    new_edge.status = "succeeded"
    report.payload = {
        "subscription_replica_manifest": {
            token.token_hash: new_edge.payload["payload"]["digest"]
        }
    }
    session.commit()
    process_one_refresh_job(
        session,
        public_url="https://core.example",
        config_cipher=cipher,
        command_deadline_seconds=3600,
        replica_settings=replica_settings,
    )
    assert job.status == "complete"
    assert job.active_slot is None
    session.close()


def test_failed_node_command_never_becomes_complete(session_factory) -> None:
    service, _, session = seeded_service(session_factory, "test-xhttp")
    user, _ = service.create_user(telegram_id=111)
    job = create_refresh_job(
        session, scope="all", actor_telegram_id=111, admin_telegram_ids=[]
    )
    process_one_refresh_job(
        session,
        public_url="https://core.example",
        config_cipher=ConfigCipher(TEST_FERNET_KEY),
        command_deadline_seconds=3600,
    )
    command = session.get(Command, job.command_ids[0])
    assert command is not None
    command.status = "failed"
    session.commit()
    process_one_refresh_job(
        session,
        public_url="https://core.example",
        config_cipher=ConfigCipher(TEST_FERNET_KEY),
        command_deadline_seconds=3600,
    )
    assert job.status == "failed"
    assert job.active_slot is None
    session.close()


def test_refresh_job_api_requires_admin_key_and_rejects_overlap(
    settings, engine
) -> None:
    app = create_app(settings, engine=engine)
    headers = {"X-Admin-Key": "synthetic-admin-key"}
    with TestClient(app) as client:
        created = client.post(
            "/api/v1/users", headers=headers, json={"telegram_id": 111}
        )
        assert created.status_code == 201
        body = {
            "scope": "admins",
            "actor_telegram_id": 111,
            "admin_telegram_ids": [111],
        }
        unauthorized = client.post("/api/v1/maintenance/refresh-jobs", json=body)
        accepted = client.post(
            "/api/v1/maintenance/refresh-jobs", headers=headers, json=body
        )
        overlap = client.post(
            "/api/v1/maintenance/refresh-jobs", headers=headers, json=body
        )
        status = client.get(
            f"/api/v1/maintenance/refresh-jobs/{accepted.json()['job_id']}",
            headers=headers,
        )
    assert unauthorized.status_code == 403
    assert accepted.status_code == 202
    assert accepted.json()["total"] == 1
    assert overlap.status_code == 409
    assert status.json()["status"] == "queued"

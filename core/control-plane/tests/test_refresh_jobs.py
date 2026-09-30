from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from control_plane.app import create_app
from control_plane.crypto import ConfigCipher
from control_plane.models import Command
from control_plane.refresh_jobs import (
    create_refresh_job,
    get_refresh_job,
    process_one_refresh_job,
)
from control_plane.services import InvalidTransition, NotFound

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
        assert saved.status == "completed"
        assert saved.active_slot is None
    assert len(session.scalars(select(Command)).all()) == before + 2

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
        assert saved.status == "completed"
        assert saved.skipped == 1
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

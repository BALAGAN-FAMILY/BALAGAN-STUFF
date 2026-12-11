from __future__ import annotations

import importlib.util
import io
import os
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from pathlib import Path
from threading import Barrier
from uuid import UUID, uuid4

import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy import create_engine, func, inspect, select, text
from sqlalchemy.exc import IntegrityError

from control_plane import node_rotations as rotations
from control_plane.app import create_app
from control_plane.crypto import ConfigCipher
from control_plane.database import Base, create_session_factory
from control_plane.dispatcher import CommandDispatcher
from control_plane.gateway import NodeGateway
from control_plane.models import (
    AuditLog,
    ClientConfig,
    Command,
    InboundInstance,
    Node,
    NodeRotation,
    NodeRotationEvent,
    UserAssignment,
    utcnow,
)
from control_plane.node_rotation_repository import RotationRepository
from control_plane.services import CoreService, InvalidTransition

from .helpers import TEST_FERNET_KEY, capability_payload
from .test_lifecycle import _result

PREVIEW = "https://preview.example/subscription/synthetic-private-token"
HEADERS = {"X-Family-Key": "synthetic-family-key", "X-Family-Admin-Id": "123"}
BASE = "/api/v1/family/node-rotations"


def core(session):
    return CoreService(
        session,
        public_url="https://core.example",
        config_cipher=ConfigCipher(TEST_FERNET_KEY),
    )


@pytest.fixture
def rotation_settings(settings):
    return settings.model_copy(
        update={
            "family_api_key": SecretStr("synthetic-family-key"),
            "node_rotation_admin_ids": [123, 456, 789],
        }
    )


@pytest.fixture
def source(session_factory):
    with session_factory() as session:
        node = core(session).register_node("neth1")
        return node.id


def awaiting(session):
    op = rotations.prepare_operation(session, "neth1", 123)
    rotations.start_operation(session, op.id)
    rotations.transition_operation(session, op.id, "queued", "provisioning")
    return rotations.transition_operation(
        session,
        op.id,
        "provisioning",
        "awaiting_test",
        {
            "candidate_id": "synthetic-cloud-id",
            "candidate_ip": "192.0.2.20",
            "test_hostname": "candidate.example",
            "test_subscription_url": ConfigCipher(TEST_FERNET_KEY).encrypt(PREVIEW),
            "selected_network": "Internet-01",
            "attempted_networks": ["Internet-01"],
        },
    )


def test_api_auth_confirmation_no_side_effects_and_preview(
    rotation_settings, engine, session_factory, source
):
    with TestClient(create_app(rotation_settings, engine=engine)) as client:
        for headers in (
            {},
            {"X-Admin-Key": "synthetic-admin-key"},
            {**HEADERS, "X-Family-Key": "wrong"},
            {**HEADERS, "X-Family-Admin-Id": "999"},
        ):
            assert client.get(BASE, headers=headers).status_code == 403
        assert (
            client.get(
                BASE, headers={"X-Family-Key": "synthetic-family-key"}
            ).status_code
            == 422
        )
        assert client.get(BASE, headers=HEADERS).json() is None
        assert (
            client.post(
                BASE + "/prepare", headers=HEADERS, json={"source_name": "arbitrary"}
            ).status_code
            == 404
        )
        assert (
            client.post(
                BASE + "/prepare",
                headers=HEADERS,
                json={"source_name": "neth1", "ssh_host": "evil"},
            ).status_code
            == 422
        )
        prepared = client.post(
            BASE + "/prepare", headers=HEADERS, json={"source_name": "neth1"}
        )
        assert prepared.status_code == 200
        assert prepared.headers["cache-control"] == "no-store"
        op_id = prepared.json()["id"]
        assert UUID(op_id)
        assert prepared.json()["stage"] == "confirmation"
        assert (
            client.post(
                BASE + "/prepare", headers=HEADERS, json={"source_name": "neth1"}
            ).json()["id"]
            == op_id
        )
        assert client.post(f"{BASE}/{op_id}/start", headers=HEADERS).status_code == 422
        for body, status in (
            ({"confirmed": False}, 409),
            ({"confirmed": "true"}, 422),
            ({"confirmed": True, "candidate_ip": "evil"}, 422),
        ):
            assert (
                client.post(
                    f"{BASE}/{op_id}/start", headers=HEADERS, json=body
                ).status_code
                == status
            )
        with session_factory() as session:
            assert session.scalar(select(func.count()).select_from(Node)) == 1
            assert session.scalar(select(func.count()).select_from(UserAssignment)) == 0
            assert session.scalar(select(func.count()).select_from(Command)) == 0
            assert rotations.get_operation(session, op_id).retirement_at is None
        for _ in range(2):
            assert (
                client.post(
                    f"{BASE}/{op_id}/start", headers=HEADERS, json={"confirmed": True}
                ).json()["stage"]
                == "queued"
            )
        with session_factory() as session:
            rotations.transition_operation(session, op_id, "queued", "provisioning")
            op = rotations.transition_operation(
                session,
                op_id,
                "provisioning",
                "awaiting_test",
                {
                    "candidate_id": "candidate",
                    "candidate_ip": "192.0.2.20",
                    "test_hostname": "test.example",
                    "test_subscription_url": ConfigCipher(TEST_FERNET_KEY).encrypt(
                        PREVIEW
                    ),
                },
            )
            assert PREVIEW not in op.test_subscription_url
            assert PREVIEW not in str(
                [item.after for item in session.scalars(select(AuditLog))]
            )
            assert "synthetic-private-token" not in str(
                [item.__dict__ for item in session.scalars(select(NodeRotationEvent))]
            )
        response = client.get(f"{BASE}/{op_id}", headers=HEADERS)
        assert response.json()["test_subscription_url"] == PREVIEW
        assert "runtime_state" not in response.json()
        assert (
            client.get(
                f"{BASE}/{op_id}", headers={**HEADERS, "X-Family-Admin-Id": "999"}
            ).status_code
            == 403
        )
        approved = client.post(f"{BASE}/{op_id}/approve", headers=HEADERS)
        assert approved.json()["stage"] == "migrating"
        assert approved.json()["test_subscription_url"] is None
        assert (
            client.post(f"{BASE}/{op_id}/approve", headers=HEADERS).status_code == 200
        )
        assert (
            client.post(
                f"{BASE}/{op_id}/reject", headers=HEADERS, json={"confirmed": True}
            ).status_code
            == 409
        )


def test_empty_allowlist_and_shared_admin_key_fail_closed(
    rotation_settings, engine, source
):
    for config in (
        rotation_settings.model_copy(update={"node_rotation_admin_ids": []}),
        rotation_settings.model_copy(
            update={"family_api_key": rotation_settings.admin_api_key}
        ),
    ):
        with TestClient(create_app(config, engine=engine)) as client:
            assert client.get(BASE, headers=HEADERS).status_code == 503


def test_cleanup_retry_history_and_cancellation(session_factory, source):
    with session_factory() as session:
        op = awaiting(session)
        assert rotations.reject_operation(session, op.id, 456).stage == "cleanup"
        assert rotations.reject_operation(session, op.id, 123).rejected_by == 456
        with pytest.raises(InvalidTransition):
            rotations.retry_operation(session, op.id, 123)
        assert rotations.prepare_operation(session, "neth1", 789).id == op.id
        rejected = rotations.transition_operation(session, op.id, "cleanup", "rejected")
        assert rejected.cleanup_completed_at is not None
        assert rejected.test_subscription_url is None
        retry = rotations.retry_operation(session, op.id, 123)
        assert retry.id != op.id and retry.stage == "confirmation"
        assert retry.attempted_networks == ["Internet-01"]
        assert rotations.retry_operation(session, op.id, 789).id == retry.id
        assert rotations.cancel_operation(session, retry.id, 789).stage == "cancelled"
        assert rotations.cancel_operation(session, retry.id, 123).cancelled_by == 789
        assert (
            rotations.prepare_operation(session, "neth1", 123).stage == "confirmation"
        )


def test_deadline_only_actual_switch_and_safe_post_switch_recovery(
    session_factory, source, monkeypatch
):
    now = datetime(2026, 11, 30, tzinfo=UTC)
    monkeypatch.setattr(rotations, "utcnow", lambda: now)
    with session_factory() as session:
        op = awaiting(session)
        rotations.approve_operation(session, op.id, 123)
        assert rotations.get_operation(session, op.id).retirement_at is None
        switched = rotations.transition_operation(
            session, op.id, "migrating", "switched"
        )
        deadline = switched.retirement_at
        assert rotations._aware(deadline) == now + timedelta(hours=3)
        now += timedelta(minutes=20)
        assert (
            rotations.transition_operation(
                session, op.id, "migrating", "switched"
            ).retirement_at
            == deadline
        )
        failed = rotations.transition_operation(
            session, op.id, "switched", "failed", {"failure_code": "DNS_VERIFY_FAILED"}
        )
        assert failed.failed_stage == "switched" and failed.active_slot == "neth1"
        with pytest.raises(InvalidTransition):
            rotations.transition_operation(session, op.id, "failed", "cleanup")
        with pytest.raises(InvalidTransition):
            rotations.retry_operation(session, op.id, 123)
        rotations.transition_operation(session, op.id, "failed", "rolling_back")
        rotations.transition_operation(
            session, op.id, "rolling_back", "cleanup", {"rollback_completed_at": now}
        )
        assert rotations.transition_operation(
            session, op.id, "cleanup", "rejected"
        ).cleanup_completed_at


def test_retirement_requires_cleanup_and_three_hours(
    session_factory, source, monkeypatch
):
    now = datetime(2026, 11, 30, tzinfo=UTC)
    monkeypatch.setattr(rotations, "utcnow", lambda: now)
    with session_factory() as session:
        op = awaiting(session)
        rotations.approve_operation(session, op.id, 123)
        rotations.transition_operation(
            session, op.id, "migrating", "switched", {"old_retirement_mode": "managed"}
        )
        with pytest.raises(InvalidTransition):
            rotations.transition_operation(session, op.id, "switched", "complete")
        rotations.transition_operation(
            session,
            op.id,
            "switched",
            "waiting_retirement",
            {"test_cleanup_completed_at": now},
        )
        with pytest.raises(InvalidTransition):
            rotations.transition_operation(
                session,
                op.id,
                "waiting_retirement",
                "complete",
                {"old_retired_at": now},
            )
        now += timedelta(hours=3)
        complete = rotations.transition_operation(
            session, op.id, "waiting_retirement", "complete", {"old_retired_at": now}
        )
        assert complete.active_slot is None and complete.completed_at


def test_plaintext_and_unsafe_checkpoints_are_rejected(session_factory, source):
    with session_factory() as session:
        op = rotations.prepare_operation(session, "neth1", 123)
        for updates in (
            {"test_subscription_url": PREVIEW},
            {"retirement_at": utcnow()},
            {"runtime_state": {"password": "private"}},
            {"runtime_state": {"endpoint": PREVIEW}},
            {"failure_code": "Error with token=private"},
        ):
            with pytest.raises(InvalidTransition):
                rotations.checkpoint_operation(session, op.id, updates)
        op = rotations.checkpoint_operation(
            session, op.id, {"runtime_state": {"identity_copied": True}}
        )
        assert op.runtime_state == {"identity_copied": True}
        op.test_subscription_url = PREVIEW
        with pytest.raises(IntegrityError):
            session.commit()
        session.rollback()


def test_durable_notification_delivery(session_factory, source):
    with session_factory() as session:
        op = awaiting(session)
        events = rotations.pending_notifications(session)
        assert events
        event_id = events[-1].id
        version = op.version
    with session_factory() as session:
        event = session.get(NodeRotationEvent, event_id)
        assert event.sequence == version and event.stage == "awaiting_test"
        rotations.acknowledge_notification(session, event_id, 123, [123, 456])
        rotations.acknowledge_notification(session, event_id, 123, [123, 456])
        assert session.get(NodeRotationEvent, event_id).delivered_admin_ids == [123]
    with session_factory() as session:
        rotations.acknowledge_notification(session, event_id, 456, [123, 456])
        assert not session.get(NodeRotationEvent, event_id).notification_pending
        with pytest.raises(InvalidTransition):
            rotations.acknowledge_notification(session, event_id, 999, [123, 456])


def test_concurrent_prepare_and_admin_decisions(tmp_path, monkeypatch):
    engine = create_engine(
        f"sqlite+pysqlite:///{tmp_path / 'rotations.db'}", connect_args={"timeout": 30}
    )
    Base.metadata.create_all(engine)
    factory = create_session_factory(engine)
    with factory() as session:
        core(session).register_node("neth1")
    barrier = Barrier(2)
    original = RotationRepository.node

    def synchronized_node(repo, name):
        node = original(repo, name)
        barrier.wait(timeout=10)
        return node

    monkeypatch.setattr(RotationRepository, "node", synchronized_node)

    def prepare(actor):
        with factory() as session:
            return rotations.prepare_operation(session, "neth1", actor).id

    with ThreadPoolExecutor(2) as pool:
        ids = list(pool.map(prepare, [123, 456]))
    assert ids[0] == ids[1]
    monkeypatch.setattr(RotationRepository, "node", original)
    with factory() as session:
        op = awaiting(session)
        op_id = op.id
    barrier = Barrier(2)
    original_cas = RotationRepository.compare_and_set

    def synchronized_cas(repo, op, values):
        barrier.wait(timeout=10)
        return original_cas(repo, op, values)

    monkeypatch.setattr(RotationRepository, "compare_and_set", synchronized_cas)

    def decide(approve):
        with factory() as session:
            try:
                return (
                    rotations.approve_operation
                    if approve
                    else rotations.reject_operation
                )(session, op_id, 123).stage
            except InvalidTransition:
                return "conflict"

    with ThreadPoolExecutor(2) as pool:
        decisions = list(pool.map(decide, [True, False]))
    assert decisions.count("conflict") == 1
    with factory() as session:
        op = rotations.get_operation(session, op_id)
        assert op.stage in {"migrating", "cleanup"}
        assert bool(op.approved_by) != bool(op.rejected_by)
        assert session.scalar(select(func.count()).select_from(NodeRotation)) == 1
    engine.dispose()


def test_migration_builds_real_schema_and_downgrades(tmp_path):
    path = Path(__file__).parents[1] / "migrations/versions/0018_node_rotations.py"
    spec = importlib.util.spec_from_file_location("rotation_migration", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    assert module.down_revision == "0017"
    engine = create_engine(f"sqlite+pysqlite:///{tmp_path / 'migration.db'}")
    with engine.begin() as connection:
        connection.exec_driver_sql("CREATE TABLE nodes (id BIGINT PRIMARY KEY)")
        module.op = Operations(MigrationContext.configure(connection))
        module.upgrade()
        columns = {
            column["name"]
            for column in inspect(connection).get_columns("node_rotations")
        }
        assert columns == set(NodeRotation.__table__.columns.keys())
        assert {
            column["name"]
            for column in inspect(connection).get_columns("node_rotation_events")
        } == set(NodeRotationEvent.__table__.columns.keys())
        module.downgrade()
        assert inspect(connection).get_table_names() == ["nodes"]
    engine.dispose()


def finish_commands(session, node_id):
    service = core(session)
    for command in session.scalars(
        select(Command)
        .where(
            Command.node_id == node_id,
            Command.status.not_in(["succeeded", "failed", "expired"]),
        )
        .order_by(Command.id)
    ).all():
        targets = command.payload["payload"]["target_inbound_instance_ids"]
        effect = (
            "disabled"
            if command.command_type == "user.disable"
            else "deleted"
            if command.command_type == "user.delete"
            else "applied"
        )
        configs = (
            [
                {
                    "inbound_instance_id": target,
                    "config_type": "uri",
                    "media_type": "text/uri-list",
                    "content": "synthetic-stable-uri",
                    "content_hash": "sha256:stable",
                }
                for target in targets
            ]
            if command.command_type in {"user.upsert", "client_configs.get"}
            else []
        )
        service.apply_command_result(
            node_id,
            _result(
                command,
                [
                    {"inbound_instance_id": target, "status": effect}
                    for target in targets
                ],
                configs,
                "succeeded",
            ),
        )


def test_migration_fences_fanout_drains_source_and_requires_fresh_readback(
    session_factory, source
):
    with session_factory() as session:
        service = core(session)
        service.update_capabilities(source, capability_payload("kept", "removed"))
        user, token = service.create_user()
        op = awaiting(session)
        rotations.approve_operation(session, op.id, 123)
        assert not rotations.quiesce_rotation_node(session, op.id)
        # Existing commands still drain to source; newly-created truth is deferred.
        dispatcher = CommandDispatcher(session_factory, NodeGateway())
        assert dispatcher._claim_node(source, 5)
        finish_commands(session, source)
        baseline_configs = service.subscription_contents(token)[1]
        assert baseline_configs
        commands_before = session.scalar(select(func.count()).select_from(Command))
        added, added_token = service.create_user()
        assert (
            session.scalar(select(func.count()).select_from(Command)) == commands_before
        )
        service.reconcile()
        assert (
            session.scalar(select(func.count()).select_from(Command)) == commands_before
        )
        assert rotations.quiesce_rotation_node(session, op.id)
        assert dispatcher._claim_node(source, 5) == []
        started = utcnow()
        assert (
            rotations.apply_rotation_migration(
                session, op.id, ["kept"], started_after=started
            )
            is None
        )
        service.update_capabilities(source, capability_payload("kept"))
        node = session.get(Node, source)
        node.connected = True
        node.last_seen = utcnow()
        session.commit()
        assert (
            session.scalar(select(func.count()).select_from(Command)) == commands_before
        )
        assert rotations.candidate_capabilities_ready(session, op.id, started, ["kept"])
        applied = rotations.apply_rotation_migration(
            session, op.id, ["kept"], started_after=started
        )
        assert applied and applied.migration_applied_at
        assert not rotations.rotation_readiness(session, op.id, started)
        current_commands = list(
            session.scalars(select(Command).where(Command.status == "queued"))
        )
        assert {command.subscription_id for command in current_commands} == {
            user.id,
            added.id,
        }
        assert {
            command.command_type
            for command in current_commands
            if command.subscription_id == user.id
        } == {"client_configs.get"}
        assert {
            command.command_type
            for command in current_commands
            if command.subscription_id == added.id
        } == {"user.upsert"}
        assert all(
            command.payload["payload"]["target_inbound_instance_ids"] == ["kept"]
            for command in current_commands
        )
        removed = session.scalar(
            select(InboundInstance).where(InboundInstance.instance_id == "removed")
        )
        assert not removed.status and removed.runtime_status == "offline"
        finish_commands(session, source)
        # Heartbeat must also prove that the candidate is still connected after replay.
        node.last_seen = utcnow()
        session.commit()
        assert rotations.rotation_readiness(
            session, op.id, started, config_cipher=service.config_cipher
        )
        assert service.subscription_contents(token)[1] == [baseline_configs[0]]
        assert service.subscription_contents(added_token)[1]
        count = session.scalar(select(func.count()).select_from(Command))
        assert rotations.apply_rotation_migration(
            session, op.id, ["kept"], started_after=started
        )
        assert session.scalar(select(func.count()).select_from(Command)) == count
        service.refresh_user_configs(user.id)
        assert session.scalar(select(Command).order_by(Command.id.desc())).payload[
            "payload"
        ]["target_inbound_instance_ids"] == ["kept"]


def test_rollback_restores_publication_and_current_truth_without_other_node_fanout(
    session_factory, source
):
    with session_factory() as session:
        service = core(session)
        service.update_capabilities(source, capability_payload("original"))
        user, token = service.create_user()
        finish_commands(session, source)
        original_configs = service.subscription_contents(token)[1]
        original_config_ids = list(
            session.scalars(
                select(ClientConfig.id).where(ClientConfig.published.is_(True))
            )
        )
        op = awaiting(session)
        rotations.approve_operation(session, op.id, 123)
        assert rotations.quiesce_rotation_node(session, op.id)
        started = utcnow()
        service.update_capabilities(source, capability_payload("replacement"))
        node = session.get(Node, source)
        node.connected = True
        node.last_seen = utcnow()
        session.commit()
        assert rotations.apply_rotation_migration(
            session, op.id, ["replacement"], started_after=started
        )
        candidate_command_ids = list(
            session.scalars(select(Command.id).where(Command.status == "queued"))
        )
        rotations.transition_operation(
            session, op.id, "migrating", "failed", {"failure_code": "READINESS_FAILED"}
        )
        rotations.transition_operation(session, op.id, "failed", "cleanup")
        restored = rotations.restore_rotation_node(session, op.id)
        assert not restored.commands_fenced and not restored.dispatch_fenced
        assert all(
            session.get(Command, item).status == "expired"
            for item in candidate_command_ids
        )
        assert (
            list(
                session.scalars(
                    select(ClientConfig.id).where(ClientConfig.published.is_(True))
                )
            )
            == original_config_ids
        )
        assert service.subscription_contents(token)[1] == original_configs
        before = session.scalar(select(func.count()).select_from(Command))
        rotations.restore_rotation_node(session, op.id)
        assert session.scalar(select(func.count()).select_from(Command)) == before
        assert not list(
            session.scalars(select(Command).where(Command.status == "queued"))
        )
        rotations.transition_operation(session, op.id, "cleanup", "rejected")


def test_identical_config_readback_updates_produced_revision(session_factory, source):
    with session_factory() as session:
        service = core(session)
        service.update_capabilities(source, capability_payload("same"))
        user, _ = service.create_user()
        finish_commands(session, source)
        first = session.scalar(select(ClientConfig))
        old_revision = first.produced_revision
        service.refresh_user_configs(user.id)
        finish_commands(session, source)
        assert session.scalar(select(func.count()).select_from(ClientConfig)) == 1
        assert first.produced_revision > old_revision


@pytest.mark.parametrize(
    ("status", "message", "retryable", "superseded", "ready"),
    [
        ("suspended", "legacy agent returned HTTP 404", False, False, True),
        ("active", "legacy agent returned HTTP 404", False, False, False),
        ("suspended", "legacy agent returned HTTP 500", False, False, False),
        ("suspended", "legacy agent returned HTTP 404", True, False, False),
        ("suspended", "legacy agent returned HTTP 404", False, True, False),
    ],
)
def test_rotation_absent_suspended_client_preserves_history_without_create(
    session_factory, source, status, message, retryable, superseded, ready
):
    with session_factory() as session:
        service = core(session)
        service.update_capabilities(source, capability_payload("kept"))
        user, _ = service.create_user()
        finish_commands(session, source)
        assignment = session.scalar(select(UserAssignment))
        user.status = status
        assignment.desired_status = status
        assignment.actual_status = status
        session.commit()
        previous = [
            (c.id, c.content, c.published, c.produced_revision)
            for c in session.scalars(select(ClientConfig))
        ]
        op = awaiting(session)
        rotations.approve_operation(session, op.id, 123)
        assert rotations.quiesce_rotation_node(session, op.id)
        started = utcnow()
        service.update_capabilities(source, capability_payload("kept"))
        node = session.get(Node, source)
        node.connected = True
        session.commit()
        rotations.apply_rotation_migration(
            session, op.id, ["kept"], started_after=started
        )
        command = session.get(Command, op.runtime_state["preserved_readback_ids"][0])
        assert command.command_type == "client_configs.get"
        error = {
            "code": "VALIDATION_FAILED",
            "message": message,
            "retryable": retryable,
            "details": {},
            "causes": [],
        }
        result = _result(
            command,
            [
                {
                    "inbound_instance_id": "kept",
                    "status": "failed",
                    "superseded": superseded,
                    "error": error,
                }
            ],
            [],
            "failed",
        )
        result["error"] = {**error, "code": "PARTIAL_TARGET_FAILURE"}
        service.apply_command_result(source, result)
        node.last_seen = utcnow()
        session.commit()
        count = session.scalar(select(func.count()).select_from(Command))
        for _ in range(2):
            assert (
                rotations.rotation_readiness(
                    session, op.id, started, config_cipher=service.config_cipher
                )
                is ready
            )
        assert session.scalar(select(func.count()).select_from(Command)) == count
        assert command.status == "failed"  # Keep the actual GET result for audit.
        assert [
            (c.id, c.content, c.published, c.produced_revision)
            for c in session.scalars(select(ClientConfig))
        ] == previous
        if ready:
            assert assignment.actual_status == "suspended"
            assert assignment.last_error is None
            assert op.runtime_state["absent_suspended_readback_ids"] == [command.id]


@pytest.mark.parametrize("receipt", ["preserved", "missing", "changed_entitlement"])
def test_rotation_unchanged_deleted_assignment_uses_frozen_receipt(
    session_factory, source, receipt
):
    with session_factory() as session:
        service = core(session)
        service.update_capabilities(source, capability_payload("kept"))
        user, _ = service.create_user()
        finish_commands(session, source)
        user.status = "deleting"
        assignment = session.scalar(select(UserAssignment))
        assignment.desired_status = "deleted"
        assignment.actual_status = "deleted"
        assignment.updated_at = utcnow() - timedelta(days=1)
        session.commit()
        before = assignment.updated_at
        op = awaiting(session)
        rotations.approve_operation(session, op.id, 123)
        assert rotations.quiesce_rotation_node(session, op.id)
        started = utcnow()
        service.update_capabilities(source, capability_payload("kept"))
        node = session.get(Node, source)
        node.connected = True
        session.commit()
        rotations.apply_rotation_migration(
            session, op.id, ["kept"], started_after=started
        )
        node.last_seen = utcnow()
        if receipt == "missing":
            op.runtime_state = {**op.runtime_state, "source_assignment_states": {}}
        elif receipt == "changed_entitlement":
            op.runtime_state = {**op.runtime_state, "original_entitlements": {}}
        session.commit()
        count = session.scalar(select(func.count()).select_from(Command))
        assert rotations.rotation_readiness(
            session, op.id, started, config_cipher=service.config_cipher
        ) is (receipt == "preserved")
        assert assignment.updated_at == before
        assert session.scalar(select(func.count()).select_from(Command)) == count
        assert not list(
            session.scalars(select(Command).where(Command.status == "queued"))
        )


def test_postgresql_migration_ddl_has_uuid_constraints_and_unique_slot():
    path = Path(__file__).parents[1] / "migrations/versions/0018_node_rotations.py"
    spec = importlib.util.spec_from_file_location("rotation_pg_ddl", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    output = io.StringIO()
    module.op = Operations(
        MigrationContext.configure(
            dialect_name="postgresql", opts={"as_sql": True, "output_buffer": output}
        )
    )
    module.upgrade()
    sql = output.getvalue()
    assert "id UUID DEFAULT gen_random_uuid()" in sql
    assert "UNIQUE (active_slot)" in sql
    assert "UNIQUE (retry_of_id)" in sql
    assert "ck_rotation_preview_encrypted" in sql


def test_rotation_migration_constraints_on_disposable_postgres():
    url = os.environ.get("BALAGAN_TEST_POSTGRES_URL")
    if not url:
        pytest.skip("requires a disposable PostgreSQL")
    engine = create_engine(url)
    with engine.connect() as connection:
        transaction = connection.begin()
        schema = "rotation_test_" + uuid4().hex
        connection.exec_driver_sql(f'CREATE SCHEMA "{schema}"')
        connection.exec_driver_sql(f'SET LOCAL search_path TO "{schema}"')
        try:
            Node.__table__.create(connection)
            path = (
                Path(__file__).parents[1] / "migrations/versions/0018_node_rotations.py"
            )
            spec = importlib.util.spec_from_file_location("rotation_pg_migration", path)
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
            module.op = Operations(MigrationContext.configure(connection))
            module.upgrade()
            node_id = connection.execute(
                Node.__table__.insert().values(name="neth1").returning(Node.id)
            ).scalar_one()
            values = dict(
                target_node_id=node_id,
                source_name="neth1",
                stage="confirmation",
                active_slot="neth1",
                actor_admin_id=123,
            )
            connection.execute(NodeRotation.__table__.insert().values(**values))
            with pytest.raises(IntegrityError), connection.begin_nested():
                connection.execute(NodeRotation.__table__.insert().values(**values))
            with pytest.raises(IntegrityError), connection.begin_nested():
                connection.execute(
                    text(
                        "UPDATE node_rotations SET test_subscription_url='https://unsafe.example/token'"
                    )
                )
            assert (
                connection.scalar(select(func.count()).select_from(NodeRotation)) == 1
            )
            module.downgrade()
        finally:
            transaction.rollback()
    engine.dispose()


@pytest.mark.parametrize("switched", [False, True])
def test_confirmed_recovery_resumes_same_attempt(
    rotation_settings, engine, session_factory, source, switched
):
    with session_factory() as session:
        op = awaiting(session)
        if switched:
            rotations.approve_operation(session, op.id, 123)
            rotations.transition_operation(session, op.id, "migrating", "switched")
        rotations.transition_operation(
            session,
            op.id,
            "switched" if switched else "awaiting_test",
            "failed",
            {"failure_code": "EXTERNAL_COMMAND_FAILED"},
        )
        identifier = op.id
    with TestClient(create_app(rotation_settings, engine=engine)) as client:
        url = f"{BASE}/{identifier}/recover"
        assert (
            client.post(url, headers=HEADERS, json={"confirmed": False}).status_code
            == 409
        )
        assert (
            client.post(
                url,
                headers={**HEADERS, "X-Family-Admin-Id": "999"},
                json={"confirmed": True},
            ).status_code
            == 403
        )
        response = client.post(url, headers=HEADERS, json={"confirmed": True})
        assert response.status_code == 200
        assert response.json()["stage"] == ("rolling_back" if switched else "cleanup")
        assert response.json()["id"] == str(identifier)
        assert client.post(url, headers=HEADERS, json={"confirmed": True}).json()[
            "id"
        ] == str(identifier)
    with session_factory() as session:
        assert rotations.get_operation(session, identifier).active_slot == "neth1"
        assert session.scalar(select(func.count()).select_from(NodeRotation)) == 1


def test_renewal_while_fenced_is_not_preserved_get(session_factory, source):
    with session_factory() as session:
        service = core(session)
        service.update_capabilities(source, capability_payload("kept"))
        user, _ = service.create_user()
        finish_commands(session, source)
        op = awaiting(session)
        rotations.approve_operation(session, op.id, 123)
        assert rotations.quiesce_rotation_node(session, op.id)
        user.expires_at = (user.expires_at or utcnow()) + timedelta(days=30)
        session.commit()
        started = utcnow()
        service.update_capabilities(source, capability_payload("kept"))
        session.get(Node, source).connected = True
        session.commit()
        rotations.apply_rotation_migration(
            session, op.id, ["kept"], started_after=started
        )
        commands = list(
            session.scalars(select(Command).where(Command.status == "queued"))
        )
        assert [item.command_type for item in commands] == ["user.upsert"]
        assert commands[0].payload["payload"]["user"]["expires_at"] is not None
        assert not rotations.rotation_readiness(
            session, op.id, started, config_cipher=service.config_cipher
        )


def test_rollback_expires_its_preserved_reads_and_restores_runtime_flags(
    session_factory, source
):
    with session_factory() as session:
        service = core(session)
        service.update_capabilities(source, capability_payload("kept", "old"))
        user, _ = service.create_user()
        finish_commands(session, source)
        old = session.scalar(
            select(InboundInstance).where(InboundInstance.instance_id == "old")
        )
        old.status = False
        old.runtime_status = "offline"
        session.commit()
        op = awaiting(session)
        rotations.approve_operation(session, op.id, 123)
        assert rotations.quiesce_rotation_node(session, op.id)
        started = utcnow()
        service.update_capabilities(
            source, capability_payload("kept", "candidate-only")
        )
        session.get(Node, source).connected = True
        session.commit()
        rotations.apply_rotation_migration(
            session, op.id, ["kept"], started_after=started
        )
        readbacks = list(op.runtime_state["preserved_readback_ids"])
        assert readbacks
        rotations.transition_operation(
            session, op.id, "migrating", "failed", {"failure_code": "READINESS_FAILED"}
        )
        rotations.recover_operation(session, op.id, 123)
        rotations.restore_rotation_node(session, op.id)
        assert all(
            session.get(Command, identifier).status == "expired"
            for identifier in readbacks
        )
        assert not list(
            session.scalars(select(Command).where(Command.status == "queued"))
        )
        states = {
            item.instance_id: (item.status, item.runtime_status)
            for item in session.scalars(select(InboundInstance))
        }
        assert states["kept"] == (True, "ready")
        assert states["old"] == (False, "offline")
        assert states["candidate-only"] == (False, "offline")
        service.reconcile()
        assert not list(
            session.scalars(select(Command).where(Command.status == "queued"))
        )


def test_fanout_excludes_disabled_but_runtime_ready_inbound(session_factory, source):
    with session_factory() as session:
        service = core(session)
        service.update_capabilities(source, capability_payload("kept", "disabled"))
        disabled = session.scalar(
            select(InboundInstance).where(InboundInstance.instance_id == "disabled")
        )
        disabled.status = False
        disabled.runtime_status = "ready"
        session.commit()
        service.create_user()
        commands = list(session.scalars(select(Command)))
        assert commands
        assert all(
            item.payload["payload"]["target_inbound_instance_ids"] == ["kept"]
            for item in commands
        )

from __future__ import annotations

from contextlib import contextmanager
from datetime import timedelta

import pytest
from sqlalchemy import event

from control_plane import node_rotations as operations
from control_plane import rotation_runtime as runtime
from control_plane.crypto import ConfigCipher
from control_plane.models import Node, NodeRotation, utcnow
from control_plane.rotation_infra import InfrastructureError, Journal

from .helpers import TEST_FERNET_KEY


@pytest.fixture
def operation_id(session_factory):
    with session_factory() as session:
        session.add(Node(name="neth1"))
        session.commit()
        operation = operations.prepare_operation(session, "neth1", 123)
        operations.start_operation(session, operation.id)
        return operation.id


class Backend:
    def __init__(self, root, active):
        self.root, self.active = root, active
        self.calls = []
        self.fail_cleanup = False
        self.source_config = {
            "node_id": 1,
            "public_ip": "192.0.2.10",
            "retirement_mode": "manual",
            "enabled_instance_ids": ["cdn", "reality", "xhttp"],
            "dns_name": "node.example",
        }
        self.dns_record = {
            "id": "dns",
            "type": "A",
            "name": "node.example",
            "content": "192.0.2.10",
            "proxied": False,
        }

    def external(self, name):
        assert not self.active, f"external call {name} inside transaction"
        self.calls.append(name)

    def source(self, operation):
        return self.source_config

    def journal(self, identifier):
        return Journal(self.root, str(identifier))

    def provision(self, operation, journal):
        self.external("provision")
        journal.once("candidate", lambda: {"id": "candidate", "ip": "192.0.2.20"})
        return {
            "id": "candidate",
            "ip": "192.0.2.20",
            "hostname": "test.example",
            "url": "https://test.example/sub/private",
            "network": "Internet-01",
        }

    def cleanup_candidate(self, operation, journal):
        self.external("cleanup_candidate")
        if self.fail_cleanup:
            raise InfrastructureError("CLEANUP_RESOURCE_RETAINED")

    def cleanup_test(self, operation, journal):
        self.external("cleanup_test")

    def retire(self, operation, journal):
        self.external("retire")

    def activate_source(self, operation, journal):
        self.external("activate_source")

    def validate_rollback(self, operation, journal):
        self.external("validate_rollback")

    def preflight_source(self, operation, journal):
        self.external("preflight_source")

    def restore_active_source(self, operation, journal):
        self.external("restore_active_source")

    def ssh_action(self, operation, journal, action):
        self.external(action)
        return True

    def playbook(self, operation, journal, name):
        self.external(name)
        return True

    def dns(self):
        backend = self

        class DNS:
            def lookup(self, name):
                backend.external("dns_lookup")
                return backend.dns_record

            def set_a(self, name, address, marker, expected=None):
                backend.external("dns_switch")
                backend.dns_record = {
                    **backend.dns_record,
                    "content": address,
                    "comment": marker,
                }
                return backend.dns_record

        return DNS()


@pytest.fixture
def runner(engine, tmp_path, monkeypatch):
    active = set()
    event.listen(engine, "begin", lambda connection: active.add(id(connection)))
    event.listen(engine, "commit", lambda connection: active.discard(id(connection)))
    event.listen(engine, "rollback", lambda connection: active.discard(id(connection)))
    backend = Backend(tmp_path, active)
    worker = runtime.RotationRunner(engine, backend, ConfigCipher(TEST_FERNET_KEY))

    @contextmanager
    def test_lock(engine, node_id):
        assert not active
        yield True

    monkeypatch.setattr(runtime, "node_lock", test_lock)
    return worker


def test_queued_provisioning_preview_is_durable_and_encrypted(runner, operation_id):
    assert runner.run_once() == 1
    assert runner.load(operation_id).stage == "provisioning"
    assert not runner.backend.calls
    assert runner.run_once() == 1
    operation = runner.load(operation_id)
    assert operation.stage == "awaiting_test"
    assert operation.candidate_id == "candidate"
    assert operation.test_subscription_url.startswith("fernet:v1:")
    assert (
        runner.cipher.decrypt(operation.test_subscription_url)
        == "https://test.example/sub/private"
    )
    assert runner.backend.calls == ["provision"]
    assert runner.run_once() == 0
    assert operation.old_retirement_mode == "manual"


def test_restart_from_provisioning_continues_same_operation(runner, operation_id):
    runner.run_once()
    reopened = runtime.RotationRunner(runner.engine, runner.backend, runner.cipher)
    reopened.run_once()
    assert reopened.load(operation_id).stage == "awaiting_test"
    assert runner.backend.journal(operation_id).data["candidate"]["id"] == "candidate"
    assert reopened.run_once() == 0


def test_failed_cleanup_retains_slot_and_resources(runner, operation_id):
    runner.run_once()
    runner.run_once()
    with runner.sessions() as session:
        operations.reject_operation(session, operation_id, 123)
    runner.backend.fail_cleanup = True
    runner.run_once()
    failed = runner.load(operation_id)
    assert failed.stage == "failed"
    assert failed.failed_stage == "cleanup"
    assert failed.failure_code == "CLEANUP_RESOURCE_RETAINED"
    assert failed.cleanup_completed_at is None
    assert failed.active_slot == "neth1"
    assert runner.run_once() == 0


def test_retirement_waits_full_deadline_and_never_deletes_manual_source(
    runner, operation_id
):
    runner.run_once()
    runner.run_once()
    with runner.sessions() as session:
        operations.approve_operation(session, operation_id, 123)
    operation = runner.load(operation_id)
    runner.transition(operation, "switched")
    runner.run_once()
    waiting = runner.load(operation_id)
    assert waiting.stage == "waiting_retirement"
    assert waiting.retirement_at is not None
    runner.run_once()
    assert runner.load(operation_id).stage == "waiting_retirement"
    assert "retire" not in runner.backend.calls
    with runner.sessions() as session:
        operation = session.get(NodeRotation, operation_id)
        operation.retirement_at = utcnow() - timedelta(seconds=1)
        session.commit()
    runner.run_once()
    assert runner.load(operation_id).stage == "complete"
    assert "retire" not in runner.backend.calls


def test_approved_handoff_orders_quiesce_freeze_capture_readback_dns(
    runner, operation_id, monkeypatch
):
    runner.run_once()
    runner.run_once()
    with runner.sessions() as session:
        operations.approve_operation(session, operation_id, 123)
    ready = {"value": False}

    def database_step(name, operation, *args, **kwargs):
        runner.backend.calls.append(name)
        if name == "rotation_readiness":
            return ready["value"]
        return True

    monkeypatch.setattr(runner, "database_step", database_step)
    runner.run_once()
    assert runner.load(operation_id).stage == "migrating"
    calls = runner.backend.calls
    assert (
        calls.index("quiesce_rotation_node")
        < calls.index("freeze")
        < calls.index("capture")
        < calls.index("promote")
    )
    assert "dns_switch" not in calls
    ready["value"] = True
    runner.run_once()
    assert runner.load(operation_id).stage == "switched"
    assert (
        calls.index("rotation_readiness")
        < calls.index("dns_switch")
        < calls.index("drain")
    )
    assert calls.count("freeze") == 1
    assert calls.count("capture") == 1
    assert calls.count("promote") == 1


def test_no_external_action_when_advisory_lock_busy(runner, operation_id, monkeypatch):
    @contextmanager
    def busy(engine, node_id):
        yield False

    monkeypatch.setattr(runtime, "node_lock", busy)
    assert runner.run_once() == 0
    assert runner.load(operation_id).stage == "queued"
    assert not runner.backend.calls


def test_native_runtime_refuses_sqlite_lock(engine):
    with pytest.raises(InfrastructureError, match="POSTGRESQL_LOCK_REQUIRED"):
        with runtime.node_lock(engine, 1):
            pytest.fail("must fail before entering work")


def test_provision_failure_never_exposes_test_url(runner, operation_id, monkeypatch):
    runner.run_once()

    def fail(operation, journal):
        raise InfrastructureError("TEST_SUBSCRIPTION_NOT_READY")

    monkeypatch.setattr(runner.backend, "provision", fail)
    runner.run_once()
    operation = runner.load(operation_id)
    assert operation.stage == "failed"
    assert operation.failure_code == "TEST_SUBSCRIPTION_NOT_READY"
    assert operation.test_subscription_url is None


def test_migration_invalid_transition_is_failure_not_infinite_retry(
    runner, operation_id, monkeypatch
):
    runner.run_once()
    runner.run_once()
    with runner.sessions() as session:
        operations.approve_operation(session, operation_id, 123)

    def invalid(*args, **kwargs):
        raise runtime.InvalidTransition("candidate report invalid")

    monkeypatch.setattr(runner, "database_step", invalid)
    runner.run_once()
    assert runner.load(operation_id).stage == "failed"


def test_migration_waits_have_durable_timeout(runner, operation_id):
    journal = runner.backend.journal(operation_id)
    runner.wait_for_migration(journal, "capabilities")
    journal.save(
        capabilities_waiting_since=(utcnow() - timedelta(minutes=16)).isoformat()
    )
    with pytest.raises(InfrastructureError, match="MIGRATION_CAPABILITIES_TIMEOUT"):
        runner.wait_for_migration(journal, "capabilities")

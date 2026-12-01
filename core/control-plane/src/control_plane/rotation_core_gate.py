"""Temporary identities and read-only outbox round trip through the real Core."""

from __future__ import annotations

import secrets
import ssl
import time
from datetime import UTC, timedelta

import httpx
from sqlalchemy import delete, select

from .messages import envelope, timestamp
from .models import (
    Command,
    CommandOutbox,
    EnrollmentToken,
    InboundInstance,
    Node,
    NodeCredential,
    NodeReport,
    NodeRotation,
    UserAssignment,
    utcnow,
)
from .rotation_infra import InfrastructureError, read_json, write_private
from .services import token_hash


def aware(value):
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value


def test_instances(identifier):
    return {
        f"rotation-test-{identifier}-{name}"
        for name in ("self-steal-reality", "self-steal-xhttp")
    }


class CoreTestGate:
    def __init__(self, sessions, *, public_url=None, ca_path=None):
        self.sessions = sessions
        self.public_url = public_url
        self.ca_path = ca_path

    def prepare(self, operation, journal):
        if self.public_url is not None:
            try:
                trust = ssl.create_default_context()
                trust.load_verify_locations(cafile=str(self.ca_path))
                response = httpx.get(
                    self.public_url.rstrip("/") + "/control/v1/features",
                    verify=trust,
                    timeout=15,
                    follow_redirects=False,
                )
                response.raise_for_status()
                if "rotation_test_identity.v1" not in response.json().get(
                    "features", []
                ):
                    raise ValueError
            except (httpx.HTTPError, OSError, ValueError, ssl.SSLError):
                raise InfrastructureError("TEST_CORE_ISOLATION_UNAVAILABLE") from None
        path = journal.root / "core-enrollment.json"
        with self.sessions() as session:
            current = session.get(NodeRotation, operation.id)
            if current is None or current.stage != "provisioning":
                raise InfrastructureError("TEST_CORE_OPERATION_NOT_PROVISIONING")
            record = session.scalar(
                select(EnrollmentToken).where(
                    EnrollmentToken.rotation_id == operation.id
                )
            )
            if record is not None:
                if not path.is_file():
                    raise InfrastructureError("TEST_CORE_ENROLLMENT_STATE_LOST")
                saved = read_json(path)
                if (
                    saved.get("rotation_id") != journal.id
                    or token_hash(saved.get("token", "")) != record.token_hash
                ):
                    raise InfrastructureError("TEST_CORE_ENROLLMENT_OWNER_MISMATCH")
                if record.consumed_at is None and aware(record.expires_at) <= utcnow():
                    raise InfrastructureError("TEST_CORE_ENROLLMENT_EXPIRED")
                return saved["token"]
            raw = secrets.token_urlsafe(48)
            # Persist first: an interrupted commit cannot leave a valid token with
            # no recoverable secret. An orphan file is replaced on the next run.
            write_private(path, {"rotation_id": journal.id, "token": raw})
            session.add(
                EnrollmentToken(
                    requested_name="rotation-test-" + journal.id,
                    token_hash=token_hash(raw),
                    rotation_id=operation.id,
                    expires_at=utcnow() + timedelta(hours=3),
                )
            )
            session.commit()
            return raw

    def check(self, operation, journal):
        """Return receipt only after authenticated capabilities AND durable result."""
        with self.sessions() as session:
            current = session.get(NodeRotation, operation.id)
            if current is None or current.stage != "provisioning":
                raise InfrastructureError("TEST_CORE_OPERATION_NOT_PROVISIONING")
            node = session.scalar(select(Node).where(Node.rotation_id == operation.id))
            if node is None:
                return None
            if (
                node.id == operation.target_node_id
                or node.name != "rotation-test-" + journal.id
            ):
                raise InfrastructureError("TEST_CORE_IDENTITY_MISMATCH")
            if (
                node.status != "active"
                or not node.connected
                or node.last_seen is None
                or aware(node.last_seen) < utcnow() - timedelta(seconds=90)
            ):
                return None
            report = session.scalar(
                select(NodeReport).where(
                    NodeReport.node_id == node.id,
                    NodeReport.report_type == "capability_report",
                )
            )
            expected = test_instances(journal.id)
            if report is None or aware(report.observed_at) < aware(node.created_at):
                return None
            instances = report.payload.get("inbound_instances", [])
            if (
                len(instances) != 2
                or {i.get("instance_id") for i in instances} != expected
                or any(i.get("status") != "ready" for i in instances)
                or "node.probe.v1" not in report.payload.get("node_capabilities", [])
            ):
                return None
            command = session.scalar(
                select(Command)
                .where(Command.node_id == node.id, Command.command_type == "node.probe")
                .order_by(Command.id.desc())
                .limit(1)
            )
            if (
                command is not None
                and command.status == "succeeded"
                and aware(command.deadline) <= utcnow()
            ):
                command = None
            if command is None:
                now = utcnow()
                command = Command(
                    node_id=node.id,
                    command_type="node.probe",
                    desired_revision=1,
                    payload={},
                    deadline=now + timedelta(minutes=3),
                )
                session.add(command)
                session.flush()
                command.payload = envelope(
                    node_id=node.id,
                    message_type="command",
                    correlation_id=str(command.id),
                    payload={
                        "command_id": command.id,
                        "command_type": "node.probe",
                        "desired_revision": 1,
                        "issued_at": timestamp(now),
                        "deadline": timestamp(command.deadline),
                        "nonce": secrets.token_hex(32),
                    },
                )
                session.add(CommandOutbox(command_id=command.id))
                session.commit()
                return None
            if (
                command.status in {"failed", "expired"}
                or aware(command.deadline) <= utcnow()
            ):
                raise InfrastructureError("TEST_CORE_PROBE_FAILED")
            if command.status != "succeeded":
                return None
            result = command.result or {}
            probe = result.get("probe", {})
            if (
                command.attempt_count < 1
                or result.get("status") != "succeeded"
                or probe.get("nonce") != command.payload["payload"]["nonce"]
                or probe.get("capability_hash") != report.report_hash
                or set(probe.get("inbound_instance_ids", [])) != expected
            ):
                raise InfrastructureError("TEST_CORE_PROBE_RESULT_INVALID")
            return {
                "rotation_id": journal.id,
                "node_id": node.id,
                "command_id": command.id,
                "checked_at": timestamp(),
                "status": "ok",
            }

    def wait(self, operation, journal):
        deadline = time.monotonic() + 180
        while time.monotonic() < deadline:
            result = self.check(operation, journal)
            if result is not None:
                journal.save(core_test_receipt=result)
                return result
            time.sleep(2)
        raise InfrastructureError("TEST_CORE_READINESS_TIMEOUT")

    def cleanup(self, operation, journal):
        with self.sessions() as session:
            # Serialize against enrollment before finding the node: otherwise a
            # concurrent enrollment could commit a new identity after our scan.
            session.scalars(
                select(EnrollmentToken)
                .where(EnrollmentToken.rotation_id == operation.id)
                .with_for_update()
            ).all()
            node = session.scalar(select(Node).where(Node.rotation_id == operation.id))
            if node is not None:
                if (
                    node.id == operation.target_node_id
                    or node.name != "rotation-test-" + journal.id
                ):
                    raise InfrastructureError("TEST_CORE_IDENTITY_MISMATCH")
                if (
                    session.scalar(
                        select(UserAssignment.id)
                        .join(InboundInstance)
                        .where(InboundInstance.node_id == node.id)
                        .limit(1)
                    )
                    is not None
                ):
                    raise InfrastructureError("TEST_CORE_UNEXPECTED_USER_ASSIGNMENT")
                command_ids = select(Command.id).where(Command.node_id == node.id)
                session.execute(
                    delete(CommandOutbox).where(
                        CommandOutbox.command_id.in_(command_ids)
                    )
                )
                for model in (Command, NodeReport, NodeCredential, InboundInstance):
                    session.execute(delete(model).where(model.node_id == node.id))
                session.delete(node)
            session.execute(
                delete(EnrollmentToken).where(
                    EnrollmentToken.rotation_id == operation.id
                )
            )
            session.commit()
        (journal.root / "core-enrollment.json").unlink(missing_ok=True)

"""Standalone runner; API processes never instantiate the infrastructure backend."""

from __future__ import annotations

import argparse
import hashlib
import logging
import signal
import threading
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import UUID

from sqlalchemy import and_, or_, select, text
from sqlalchemy.engine import Engine

from . import node_rotations as operations
from .config import Settings
from .crypto import ConfigCipher
from .database import create_database_engine, create_session_factory
from .models import NodeRotation, utcnow
from .rotation_infra import (
    InfrastructureBackend,
    InfrastructureError,
    Journal,
    RotationManifest,
)
from .services import InvalidTransition

logger = logging.getLogger("control_plane.rotation")
RUNNABLE = (
    "queued",
    "provisioning",
    "migrating",
    "switched",
    "waiting_retirement",
    "cleanup",
    "rolling_back",
)


@contextmanager
def node_lock(engine: Engine, node_id: int):
    if engine.dialect.name != "postgresql":
        raise InfrastructureError("POSTGRESQL_LOCK_REQUIRED")
    digest = hashlib.sha256(f"balagan:node-rotation:{node_id}".encode()).digest()
    key = int.from_bytes(digest[:8], "big", signed=True)
    with engine.connect().execution_options(isolation_level="AUTOCOMMIT") as connection:
        acquired = bool(
            connection.execute(
                text("SELECT pg_try_advisory_lock(:key)"), {"key": key}
            ).scalar()
        )
        try:
            yield acquired
        finally:
            if acquired:
                connection.execute(
                    text("SELECT pg_advisory_unlock(:key)"), {"key": key}
                )


def aware(value: datetime) -> datetime:
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value


class RotationRunner:
    def __init__(
        self, engine: Engine, backend: InfrastructureBackend, cipher: ConfigCipher
    ):
        self.engine, self.backend, self.cipher = engine, backend, cipher
        self.sessions = create_session_factory(engine)

    def load(self, operation_id: UUID) -> NodeRotation:
        with self.sessions() as session:
            operation = operations.get_operation(session, operation_id)
            session.expunge(operation)
            return operation

    def transition(self, operation: NodeRotation, stage: str, **updates):
        with self.sessions() as session:
            return operations.transition_operation(
                session, operation.id, operation.stage, stage, updates
            )

    def checkpoint(self, operation: NodeRotation, **updates):
        with self.sessions() as session:
            return operations.checkpoint_operation(
                session, operation.id, updates, expected_stage=operation.stage
            )

    def database_step(self, name: str, operation: NodeRotation, *args, **kwargs):
        with self.sessions() as session:
            result = getattr(operations, name)(session, operation.id, *args, **kwargs)
            session.commit()
            return result

    def run_once(self) -> int:
        with self.sessions() as session:
            ids = list(
                session.execute(
                    select(NodeRotation.id, NodeRotation.target_node_id)
                    .where(
                        or_(
                            NodeRotation.stage.in_(RUNNABLE),
                            and_(
                                NodeRotation.stage == "failed",
                                NodeRotation.runtime_state["pre_switch_restore_pending"]
                                .as_boolean()
                                .is_(True),
                            ),
                        ),
                        (NodeRotation.next_attempt_at.is_(None))
                        | (NodeRotation.next_attempt_at <= utcnow()),
                    )
                    .order_by(NodeRotation.created_at)
                    .limit(32)
                )
            )
        count = 0
        for operation_id, node_id in ids:
            with node_lock(self.engine, node_id) as acquired:
                if not acquired:
                    continue
                operation = self.load(operation_id)
                if operation.stage == "failed":
                    self.restore_failed_source(operation)
                    count += 1
                    continue
                if operation.stage not in RUNNABLE:
                    continue
                try:
                    self.advance(operation)
                except Exception as error:
                    if (
                        isinstance(error, InvalidTransition)
                        and self.load(operation_id).stage != operation.stage
                    ):
                        # Administrator cancel/reject won the stage CAS.
                        continue
                    code = (
                        error.code
                        if isinstance(error, InfrastructureError)
                        else "ROTATION_STEP_FAILED"
                    )
                    logger.error("rotation operation=%s code=%s", operation_id, code)
                    current = self.load(operation_id)
                    journal = self.backend.journal(operation_id)
                    if "candidate" in journal.data:
                        self.checkpoint(
                            current,
                            candidate_id=journal.data["candidate"]["id"],
                            candidate_ip=journal.data["candidate"]["ip"],
                            selected_network=journal.data.get("network"),
                            attempted_networks=list(
                                dict.fromkeys(
                                    [
                                        *current.attempted_networks,
                                        *(
                                            [journal.data["network"]]
                                            if journal.data.get("network")
                                            else []
                                        ),
                                    ]
                                )
                            ),
                        )
                        current = self.load(operation_id)
                    if current.stage == "migrating" and journal.data.get(
                        "dns_switch_intent"
                    ):
                        source = self.backend.source(current)
                        try:
                            dns = self.backend.dns()
                            record = dns.lookup(source["dns_name"])
                            if dns.matches(
                                record,
                                name=source["dns_name"],
                                address=current.candidate_ip,
                                marker="balagan-rotation:" + journal.id,
                            ):
                                journal.save(production_dns_after=record)
                                self.transition(current, "switched")
                                current = self.load(operation_id)
                        except InfrastructureError:
                            code = "DNS_OUTCOME_UNCERTAIN_RETAINED"
                    if current.stage in RUNNABLE:
                        restore_pending = (
                            current.stage == "migrating"
                            and bool(journal.data.get("freeze_intent"))
                            and not journal.data.get("dns_switch_intent")
                        ) or (
                            current.stage == "provisioning"
                            and bool(journal.data.get("test_stop_intent"))
                            and not journal.data.get("test_source_restarted")
                        )
                        self.transition(
                            current,
                            "failed",
                            failure_code=code,
                            runtime_state={
                                "pre_switch_restore_pending": restore_pending
                            },
                        )
                        if restore_pending:
                            self.restore_failed_source(self.load(operation_id))
                count += 1
        return count

    def restore_failed_source(self, operation: NodeRotation) -> None:
        journal = self.backend.journal(operation.id)
        try:
            if operation.switched_at or journal.data.get("dns_switch_intent"):
                raise InfrastructureError("DNS_OUTCOME_UNCERTAIN_RETAINED")
            source = self.backend.source(operation)
            record = self.backend.dns().lookup(source["dns_name"])
            if (
                not record
                or record.get("type") != "A"
                or record.get("proxied") is not False
                or record.get("content") != operation.old_server_ip
            ):
                raise InfrastructureError("SOURCE_RESTORE_DNS_MISMATCH")
            if operation.failed_stage == "provisioning" and source.get("disk_clone"):
                self.backend.clone_call(operation, journal, "action", "restore_source")
                journal.save(test_source_restarted=True)
                self.checkpoint(
                    self.load(operation.id),
                    runtime_state={"pre_switch_restore_pending": False},
                    next_attempt_at=None,
                )
                return
            journal.once(
                "candidate_stopped",
                lambda: self.backend.ssh_action(operation, journal, "stop_candidate"),
            )
            # Restore Core before reopening the old agent's command channel.
            self.database_step("restore_rotation_node", operation)
            journal.once(
                "source_restored",
                lambda: self.backend.ssh_action(operation, journal, "restore_source"),
            )
            self.checkpoint(
                self.load(operation.id),
                runtime_state={"pre_switch_restore_pending": False},
                next_attempt_at=None,
            )
        except Exception:
            logger.error(
                "rotation operation=%s source restoration pending", operation.id
            )
            self.checkpoint(
                self.load(operation.id),
                next_attempt_at=utcnow() + timedelta(seconds=30),
            )

    def retry_finalization(self, operation_id: UUID) -> None:
        operation = self.load(operation_id)
        with node_lock(self.engine, operation.target_node_id) as acquired:
            if not acquired:
                raise InfrastructureError("ROTATION_LOCK_BUSY")
            operation = self.load(operation_id)
            if operation.stage in {"switched", "waiting_retirement", "complete"}:
                return
            if (
                operation.stage != "failed"
                or operation.failed_stage != "switched"
                or not operation.approved_by
                or not operation.switched_at
                or not operation.migration_applied_at
                or operation.rollback_completed_at
                or operation.old_retired_at
            ):
                raise InfrastructureError("FINALIZATION_RETRY_FORBIDDEN")
            journal = self.backend.journal(operation_id)
            if (
                not journal.data.get("production_dns_after")
                or journal.data.get("source_restored")
                or journal.data.get("candidate_stopped")
            ):
                raise InfrastructureError("FINALIZATION_RETRY_FORBIDDEN")
            source = self.backend.source(operation)
            dns = self.backend.dns()
            record = dns.lookup(source["dns_name"])
            expected = journal.data["production_dns_after"]
            if (
                not record
                or any(
                    record.get(key) != expected.get(key)
                    for key in (
                        "id",
                        "type",
                        "name",
                        "content",
                        "proxied",
                        "comment",
                        "modified_on",
                    )
                )
                or not dns.matches(
                    record,
                    name=source["dns_name"],
                    address=operation.candidate_ip,
                    marker="balagan-rotation:" + journal.id,
                )
            ):
                raise InfrastructureError("FINALIZATION_DNS_MISMATCH")
            if not self.database_step(
                "candidate_capabilities_ready",
                operation,
                datetime.fromisoformat(journal.data["candidate_started_after"]),
                source["enabled_instance_ids"],
            ):
                raise InfrastructureError("FINALIZATION_CORE_NOT_READY")
            self.transition(operation, "switched")

    def advance(self, operation: NodeRotation) -> None:
        source = self.backend.source(operation)
        journal = self.backend.journal(operation.id)
        if operation.stage == "queued":
            self.transition(
                operation,
                "provisioning",
                old_server_id=source.get("server_id"),
                old_server_ip=source["public_ip"],
                old_provider=source.get("provider", "external"),
                old_retirement_mode=source.get("retirement_mode", "manual"),
                attempt_count=operation.attempt_count + 1,
            )
        elif operation.stage == "provisioning":
            candidate = self.backend.provision(operation, journal)
            self.transition(
                operation,
                "awaiting_test",
                candidate_id=candidate["id"],
                candidate_ip=candidate["ip"],
                selected_network=candidate["network"],
                attempted_networks=list(
                    dict.fromkeys([*operation.attempted_networks, candidate["network"]])
                ),
                test_hostname=candidate["hostname"],
                test_subscription_url=self.cipher.encrypt(candidate["url"]),
            )
        elif operation.stage == "migrating":
            self.migrate(operation, journal)
        elif operation.stage == "switched":
            journal.once(
                "source_draining",
                lambda: self.backend.ssh_action(operation, journal, "drain"),
            )
            journal.once(
                "public_health_verified",
                lambda: self.backend.playbook(operation, journal, "verify-public"),
            )
            self.backend.activate_source(operation, journal)
            self.backend.cleanup_test(operation, journal)
            self.transition(
                operation, "waiting_retirement", test_cleanup_completed_at=utcnow()
            )
        elif operation.stage == "waiting_retirement":
            if not operation.retirement_at or utcnow() < aware(operation.retirement_at):
                return
            if operation.old_retirement_mode == "managed":
                self.backend.retire(operation, journal)
                self.checkpoint(operation, old_retired_at=utcnow())
                operation = self.load(operation.id)
            self.transition(operation, "complete")
        elif operation.stage == "cleanup":
            self.backend.cleanup_candidate(operation, journal)
            self.database_step("restore_rotation_node", operation)
            self.transition(
                operation, "cancelled" if operation.cancelled_by else "rejected"
            )
        elif operation.stage == "rolling_back":
            self.rollback(operation, journal)

    def migrate(self, operation: NodeRotation, journal: Journal) -> None:
        if not operation.approved_by:
            raise InfrastructureError("APPROVAL_REQUIRED")
        if not journal.data.get("source_frozen"):
            self.backend.preflight_source(operation, journal)
            if not self.database_step("quiesce_rotation_node", operation):
                self.wait_for_migration(journal, "quiesce")
                return
            # Write intent before stopping either service. Cleanup must restore even
            # when SSH disconnects after stop but before its successful reply.
            journal.save(freeze_intent=True)
            journal.once(
                "source_frozen",
                lambda: self.backend.ssh_action(operation, journal, "freeze"),
            )
        journal.once(
            "captured", lambda: self.backend.playbook(operation, journal, "capture")
        )
        if "candidate_started_after" not in journal.data:
            journal.save(candidate_started_after=utcnow().isoformat())
        journal.once(
            "promoted", lambda: self.backend.playbook(operation, journal, "promote")
        )
        started_after = datetime.fromisoformat(journal.data["candidate_started_after"])
        source = self.backend.source(operation)
        if not self.database_step(
            "candidate_capabilities_ready",
            operation,
            started_after,
            source["enabled_instance_ids"],
        ):
            self.wait_for_migration(journal, "capabilities")
            return
        self.database_step(
            "apply_rotation_migration",
            operation,
            source["enabled_instance_ids"],
            config_cipher=self.cipher,
            started_after=started_after,
        )
        if not self.database_step(
            "rotation_readiness",
            operation,
            started_after=started_after,
            config_cipher=self.cipher,
        ):
            self.wait_for_migration(journal, "readback")
            return
        dns = self.backend.dns()
        name = source["dns_name"]
        if "production_dns_before" not in journal.data:
            before = dns.lookup(name)
            if (
                not before
                or before.get("type") != "A"
                or before.get("proxied") is not False
                or before.get("content") != operation.old_server_ip
            ):
                raise InfrastructureError("PRODUCTION_DNS_BASELINE_MISMATCH")
            journal.save(production_dns_before=before)
        # Marker+address readback recovers a PATCH whose reply was lost.
        journal.save(dns_switch_intent=True)
        journal.once(
            "production_dns_after",
            lambda: dns.set_a(
                name,
                operation.candidate_ip,
                "balagan-rotation:" + journal.id,
                expected=journal.data["production_dns_before"],
            ),
        )
        # Persist actual switch before restarting source/drain cleanup can fail.
        self.transition(operation, "switched")
        journal.once(
            "source_draining",
            lambda: self.backend.ssh_action(operation, journal, "drain"),
        )

    def wait_for_migration(self, journal: Journal, phase: str) -> None:
        key = phase + "_waiting_since"
        if key not in journal.data:
            journal.save(**{key: utcnow().isoformat()})
        elapsed = (
            utcnow() - aware(datetime.fromisoformat(journal.data[key]))
        ).total_seconds()
        if elapsed >= 900:
            raise InfrastructureError("MIGRATION_" + phase.upper() + "_TIMEOUT")

    def rollback(self, operation: NodeRotation, journal: Journal) -> None:
        self.backend.validate_rollback(operation, journal)
        source = self.backend.source(operation)
        before = journal.data["production_dns_before"]
        after = journal.data.get("production_dns_after")
        if not after:
            raise InfrastructureError("DNS_ROLLBACK_BASELINE_MISSING")
        self.backend.dns().set_a(
            source["dns_name"],
            before["content"],
            before.get("comment", ""),
            expected=after,
        )
        journal.once(
            "candidate_stopped",
            lambda: self.backend.ssh_action(operation, journal, "stop_candidate"),
        )
        self.database_step("restore_rotation_node", operation)
        journal.once(
            "source_restored",
            lambda: self.backend.ssh_action(operation, journal, "restore_source"),
        )
        self.backend.restore_active_source(operation, journal)
        self.transition(operation, "cleanup", rollback_completed_at=utcnow())


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--manifest", type=Path, default=Path("/run/rotation/manifest.yml")
    )
    parser.add_argument("--once", action="store_true")
    parser.add_argument("--retry-finalization", type=UUID)
    parser.add_argument("--poll-seconds", type=float, default=5)
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO)
    # HTTP transport debug logging may reveal Authorization or subscription paths.
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpcore").setLevel(logging.WARNING)
    settings = Settings()
    if not settings.client_config_fernet_key:
        raise InfrastructureError("CONFIG_ENCRYPTION_KEY_REQUIRED")
    engine = create_database_engine(settings.database_url)
    if engine.dialect.name != "postgresql":
        raise InfrastructureError("POSTGRESQL_LOCK_REQUIRED")
    from .rotation_core_gate import CoreTestGate

    manifest = RotationManifest.load(args.manifest)
    if manifest.ansible["vars"]["rotation_test"]["core_url"].rstrip(
        "/"
    ) != settings.public_url.rstrip("/"):
        raise InfrastructureError("TEST_CORE_PUBLIC_URL_MISMATCH")

    runner = RotationRunner(
        engine,
        InfrastructureBackend(
            manifest,
            CoreTestGate(
                create_session_factory(engine),
                public_url=settings.public_url,
                ca_path=Path(
                    manifest.ansible["vars"]["rotation_test"]["ca_certificate"]
                ),
            ),
        ),
        ConfigCipher(settings.client_config_fernet_key.get_secret_value()),
    )
    if args.retry_finalization:
        try:
            runner.retry_finalization(args.retry_finalization)
        finally:
            engine.dispose()
        return
    stop = threading.Event()
    for sig in (signal.SIGTERM, signal.SIGINT):
        signal.signal(sig, lambda *_: stop.set())
    try:
        while not stop.is_set():
            try:
                runner.run_once()
            except Exception:
                logger.error("rotation worker iteration failed")
                if args.once:
                    raise InfrastructureError("WORKER_ITERATION_FAILED") from None
            if args.once or stop.wait(max(0.1, args.poll_seconds)):
                break
    finally:
        engine.dispose()


if __name__ == "__main__":
    main()

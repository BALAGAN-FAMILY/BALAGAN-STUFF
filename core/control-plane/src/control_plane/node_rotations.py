"""Durable rotation state. External effects belong to the advisory-locked runner."""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Collection
from datetime import UTC, datetime, timedelta
from ipaddress import ip_address
from typing import Any
from uuid import UUID

from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from .crypto import ConfigCipher
from .messages import timestamp
from .models import (
    ClientConfig,
    Command,
    CommandOutbox,
    InboundInstance,
    Node,
    NodeReport,
    NodeRotation,
    NodeRotationEvent,
    Subscription,
    UserAssignment,
    utcnow,
)
from .node_rotation_repository import RotationRepository
from .services import TERMINAL_COMMAND_STATES, CoreService, InvalidTransition, NotFound

TERMINAL_STAGES = frozenset({"complete", "rejected", "cancelled"})
TRANSITIONS = {
    "confirmation": {"queued", "cancelled"},
    "queued": {"provisioning", "cleanup", "failed"},
    "provisioning": {"awaiting_test", "cleanup", "failed"},
    "awaiting_test": {"migrating", "cleanup", "failed"},
    "migrating": {"switched", "failed"},
    "switched": {"waiting_retirement", "complete", "failed"},
    "waiting_retirement": {"complete", "failed"},
    "cleanup": {"rejected", "cancelled", "failed"},
    "failed": {"cleanup", "rolling_back", "switched"},
    "rolling_back": {"cleanup", "failed"},
}
UPDATE_FIELDS = frozenset(
    {
        "candidate_id",
        "candidate_ip",
        "test_hostname",
        "test_subscription_url",
        "old_server_id",
        "old_server_ip",
        "old_provider",
        "old_retirement_mode",
        "selected_network",
        "attempted_networks",
        "test_cleanup_completed_at",
        "old_retired_at",
        "rollback_completed_at",
        "failure_code",
        "attempt_count",
        "next_attempt_at",
        "approved_by",
        "rejected_by",
        "cancelled_by",
        "runtime_state",
        "commands_fenced",
        "dispatch_fenced",
        "migration_applied_at",
    }
)


def _uuid(value: UUID | str) -> UUID:
    try:
        return UUID(str(value))
    except ValueError:
        raise NotFound("node rotation not found") from None


def get_operation(session: Session, op_id: UUID | str) -> NodeRotation:
    operation = RotationRepository(session).get(_uuid(op_id))
    if operation is None:
        raise NotFound("node rotation not found")
    return operation


def current_operation(
    session: Session, source_name: str = "neth1"
) -> NodeRotation | None:
    return RotationRepository(session).current(source_name)


def prepare_operation(
    session: Session, source_name: str, actor_admin_id: int
) -> NodeRotation:
    repo = RotationRepository(session)
    current = repo.current(source_name, active_only=True)
    if current:
        return current
    previous = repo.current(source_name)
    if previous and previous.stage == "rejected":
        return retry_operation(session, previous.id, actor_admin_id)
    return _create_operation(session, source_name, actor_admin_id)


def _create_operation(
    session: Session,
    source_name: str,
    actor_admin_id: int,
    previous: NodeRotation | None = None,
) -> NodeRotation:
    repo = RotationRepository(session)
    node = repo.node(source_name)
    if node is None or node.role != "vpn":
        raise NotFound("rotation source node not found")
    if type(actor_admin_id) is not int or not 0 < actor_admin_id < 2**63:
        raise InvalidTransition("invalid rotation administrator")
    operation = NodeRotation(
        target_node_id=node.id,
        source_name=source_name,
        active_slot=source_name,
        stage="confirmation",
        actor_admin_id=actor_admin_id,
        attempted_networks=list(previous.attempted_networks) if previous else [],
        retry_of_id=previous.id if previous else None,
    )
    session.add(operation)
    try:
        session.flush()
        repo.record(operation, previous_stage=None, notify=False)
        session.commit()
        return operation
    except IntegrityError:
        session.rollback()
        winner = repo.retry(previous.id) if previous else None
        winner = winner or repo.current(source_name, active_only=True)
        if winner:
            return winner
        raise InvalidTransition("another rotation won the active slot") from None


def retry_operation(
    session: Session, op_id: UUID | str, actor_admin_id: int
) -> NodeRotation:
    operation = get_operation(session, op_id)
    if operation.stage != "rejected" or operation.cleanup_completed_at is None:
        raise InvalidTransition(
            "retry requires rejected operation with completed cleanup"
        )
    repo = RotationRepository(session)
    existing = repo.retry(operation.id)
    if existing:
        return existing
    if repo.current(operation.source_name, active_only=True):
        raise InvalidTransition("a rotation is already active")
    return _create_operation(session, operation.source_name, actor_admin_id, operation)


def start_operation(session: Session, op_id: UUID | str) -> NodeRotation:
    operation = get_operation(session, op_id)
    if operation.stage in {
        "queued",
        "provisioning",
        "awaiting_test",
        "migrating",
        "switched",
        "waiting_retirement",
        "complete",
    }:
        return operation
    return transition_operation(session, op_id, "confirmation", "queued")


def approve_operation(
    session: Session, op_id: UUID | str, actor_admin_id: int
) -> NodeRotation:
    operation = get_operation(session, op_id)
    if operation.approved_by is not None and operation.stage in {
        "migrating",
        "switched",
        "waiting_retirement",
        "complete",
    }:
        return operation
    return transition_operation(
        session, op_id, "awaiting_test", "migrating", {"approved_by": actor_admin_id}
    )


def reject_operation(
    session: Session, op_id: UUID | str, actor_admin_id: int
) -> NodeRotation:
    operation = get_operation(session, op_id)
    if operation.rejected_by is not None and operation.stage in {"cleanup", "rejected"}:
        return operation
    if operation.stage != "awaiting_test":
        raise InvalidTransition("only an awaiting test can be rejected")
    return transition_operation(
        session, op_id, "awaiting_test", "cleanup", {"rejected_by": actor_admin_id}
    )


def cancel_operation(
    session: Session, op_id: UUID | str, actor_admin_id: int
) -> NodeRotation:
    operation = get_operation(session, op_id)
    if operation.cancelled_by is not None and operation.stage in {
        "cleanup",
        "cancelled",
    }:
        return operation
    if operation.stage not in {
        "confirmation",
        "queued",
        "provisioning",
        "awaiting_test",
    }:
        raise InvalidTransition("rotation can no longer be cancelled")
    return transition_operation(
        session,
        op_id,
        operation.stage,
        "cancelled" if operation.stage == "confirmation" else "cleanup",
        {"cancelled_by": actor_admin_id},
    )


def recover_operation(
    session: Session, op_id: UUID | str, actor_admin_id: int
) -> NodeRotation:
    operation = get_operation(session, op_id)
    if operation.stage in {"cleanup", "rolling_back"} and operation.runtime_state.get(
        "recovery_admin_id"
    ):
        return operation
    if operation.stage != "failed":
        raise InvalidTransition("recovery requires a failed operation")
    return transition_operation(
        session,
        op_id,
        "failed",
        "rolling_back" if operation.switched_at else "cleanup",
        {"runtime_state": {"recovery_admin_id": actor_admin_id}},
    )


def _aware(value: datetime) -> datetime:
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


def _entitlement_fingerprint(user: Subscription) -> str:
    return hashlib.sha256(
        json.dumps(
            {
                "generation": user.generation,
                "status": user.status,
                "access_tier": user.access_tier,
                "expires_at": _aware(user.expires_at).isoformat()
                if user.expires_at
                else None,
            },
            sort_keys=True,
        ).encode()
    ).hexdigest()


def _validate_updates(values: dict[str, Any]) -> None:
    if values.keys() - UPDATE_FIELDS:
        raise InvalidTransition("unsupported rotation update fields")
    for key in ("candidate_ip", "old_server_ip"):
        if values.get(key) is not None:
            try:
                ip_address(values[key])
            except ValueError:
                raise InvalidTransition("invalid rotation IP address") from None
    for key in ("approved_by", "rejected_by", "cancelled_by"):
        if key in values and (
            type(values[key]) is not int or not 0 < values[key] < 2**63
        ):
            raise InvalidTransition("invalid rotation administrator")
    if (
        "test_subscription_url" in values
        and values["test_subscription_url"] is not None
    ):
        if not isinstance(values["test_subscription_url"], str) or not re.fullmatch(
            r"fernet:v1:[A-Za-z0-9_=-]{80,}", values["test_subscription_url"]
        ):
            raise InvalidTransition(
                "rotation preview must be encrypted by ConfigCipher"
            )
    if values.get("failure_code") is not None and not re.fullmatch(
        r"[A-Za-z0-9_]{1,64}", values["failure_code"]
    ):
        raise InvalidTransition("failure must be a safe machine code")
    if "runtime_state" in values:
        _validate_runtime_state(values["runtime_state"])


def _validate_runtime_state(value: Any, depth: int = 0) -> None:
    # No credentials, opaque commands or token URLs in durable event/runtime metadata.
    if depth > 8:
        raise InvalidTransition("runtime state is too deep")
    if isinstance(value, dict):
        for key, child in value.items():
            if not isinstance(key, str) or re.search(
                r"password|secret|token|private|credential|subscription_url", key, re.I
            ):
                raise InvalidTransition("runtime state contains a secret field")
            _validate_runtime_state(child, depth + 1)
    elif isinstance(value, list):
        for child in value:
            _validate_runtime_state(child, depth + 1)
    elif isinstance(value, str):
        if len(value) > 1024 or "://" in value or "PRIVATE KEY" in value:
            raise InvalidTransition("runtime state contains unsafe text")
    elif value is not None and type(value) not in {bool, int, float}:
        raise InvalidTransition("runtime state must be JSON")


def transition_operation(
    session: Session,
    op_id: UUID | str,
    expected_stage: str | Collection[str],
    stage: str,
    updates: dict[str, Any] | None = None,
) -> NodeRotation:
    repo = RotationRepository(session)
    operation = get_operation(session, op_id)
    expected = (
        {expected_stage} if isinstance(expected_stage, str) else set(expected_stage)
    )
    if operation.stage == stage and operation.stage not in expected:
        return operation
    if operation.stage not in expected:
        raise InvalidTransition("rotation stage changed")
    checkpoint = operation.stage == stage
    if not checkpoint and stage not in TRANSITIONS.get(operation.stage, set()):
        raise InvalidTransition("invalid rotation transition")
    if checkpoint and operation.stage in TERMINAL_STAGES:
        return operation
    values = dict(updates or {})
    _validate_updates(values)
    if "runtime_state" in values:
        for key in (
            "original_inbounds",
            "original_runtime_statuses",
            "original_entitlements",
            "original_config_ids",
        ):
            if (
                key in operation.runtime_state
                and key in values["runtime_state"]
                and values["runtime_state"][key] != operation.runtime_state[key]
            ):
                raise InvalidTransition("source recovery snapshot is immutable")
        values["runtime_state"] = {**operation.runtime_state, **values["runtime_state"]}
    now = utcnow()
    if stage == "migrating" and not checkpoint:
        if not values.get("approved_by") or not operation.test_subscription_url:
            raise InvalidTransition("migration requires administrator test approval")
        values["commands_fenced"] = True
        values["migration_started_at"] = now
    if (
        operation.switched_at
        and stage == "cleanup"
        and not values.get("rollback_completed_at", operation.rollback_completed_at)
    ):
        raise InvalidTransition("post-switch cleanup requires confirmed rollback")
    if stage == "rolling_back" and operation.switched_at is None:
        raise InvalidTransition("rollback requires an actual switch")
    if stage == "awaiting_test":
        merged = {
            key: values.get(key, getattr(operation, key))
            for key in (
                "candidate_id",
                "candidate_ip",
                "test_hostname",
                "test_subscription_url",
            )
        }
        if not all(merged.values()):
            raise InvalidTransition("test resources and encrypted preview are required")
    if stage == "switched" and not checkpoint:
        if not operation.approved_by:
            raise InvalidTransition("cutover requires approval")
        if operation.stage == "failed":
            if (
                operation.failed_stage != "switched"
                or operation.migration_applied_at is None
                or operation.switched_at is None
                or operation.retirement_at is None
                or operation.rollback_completed_at is not None
                or operation.old_retired_at is not None
            ):
                raise InvalidTransition("only an unfinished cutover can be retried")
            values.update(failure_code=None, failed_stage=None, next_attempt_at=None)
        else:
            values.update(switched_at=now, retirement_at=now + timedelta(hours=3))
    if stage == "failed" and not checkpoint:
        if not values.get("failure_code"):
            raise InvalidTransition("failure requires a safe code")
        values["failed_stage"] = operation.stage
    if stage in {"rejected", "cancelled"}:
        actor = (
            operation.rejected_by
            if stage == "rejected"
            else values.get("cancelled_by", operation.cancelled_by)
        )
        if not actor:
            # Failed pre-cutover recovery is recorded as a rejected attempt.
            if stage == "rejected" and operation.failed_stage:
                values["rejected_by"] = operation.actor_admin_id
            else:
                raise InvalidTransition(
                    "terminal cleanup requires administrator decision"
                )
        values.update(cleanup_completed_at=now, test_subscription_url=None)
    if stage == "complete":
        cleaned = values.get(
            "test_cleanup_completed_at", operation.test_cleanup_completed_at
        )
        if operation.switched_at is None or cleaned is None:
            raise InvalidTransition("completion requires switch and test cleanup")
        if operation.old_retirement_mode == "managed":
            retired = values.get("old_retired_at", operation.old_retired_at)
            if (
                not operation.retirement_at
                or now < _aware(operation.retirement_at)
                or retired is None
                or _aware(retired) < _aware(operation.retirement_at)
            ):
                raise InvalidTransition("old server retirement is not due or confirmed")
        values["test_subscription_url"] = None
    if stage in TERMINAL_STAGES:
        values.update(active_slot=None, completed_at=now)
    values["stage"] = stage
    # Serialize with command fanout/dispatch when changing the migration fence.
    repo.lock_node(operation.target_node_id)
    if stage == "migrating" and not checkpoint:
        inbounds = list(
            session.scalars(
                select(InboundInstance).where(
                    InboundInstance.node_id == operation.target_node_id
                )
            )
        )
        config_ids = list(
            session.scalars(
                select(ClientConfig.id)
                .join(UserAssignment, ClientConfig.assignment_id == UserAssignment.id)
                .where(
                    UserAssignment.inbound_instance_id.in_(
                        [item.id for item in inbounds]
                    ),
                    ClientConfig.published.is_(True),
                )
            )
        )
        values["runtime_state"] = {
            **operation.runtime_state,
            "original_inbounds": {item.instance_id: item.status for item in inbounds},
            "original_runtime_statuses": {
                item.instance_id: item.runtime_status for item in inbounds
            },
            "original_entitlements": {
                str(user.id): _entitlement_fingerprint(user)
                for user in session.scalars(select(Subscription))
            },
            "original_config_ids": config_ids,
        }
    old_stage = operation.stage
    if not repo.compare_and_set(operation, values):
        session.rollback()
        winner = get_operation(session, op_id)
        if winner.stage == stage:
            return winner
        raise InvalidTransition("another administrator or worker changed the rotation")
    operation = get_operation(session, op_id)
    repo.record(operation, previous_stage=old_stage, notify=not checkpoint)
    session.commit()
    return operation


def checkpoint_operation(
    session: Session,
    op_id: UUID | str,
    updates: dict[str, Any] | None = None,
    *,
    expected_stage: str | None = None,
    **fields: Any,
) -> NodeRotation:
    operation = get_operation(session, op_id)
    return transition_operation(
        session,
        op_id,
        expected_stage or operation.stage,
        expected_stage or operation.stage,
        {**(updates or {}), **fields},
    )


def pending_notifications(
    session: Session, limit: int = 100
) -> list[NodeRotationEvent]:
    return list(
        session.scalars(
            select(NodeRotationEvent)
            .where(
                NodeRotationEvent.notification_pending.is_(True),
                NodeRotationEvent.notification_available_at <= utcnow(),
            )
            .order_by(NodeRotationEvent.created_at, NodeRotationEvent.sequence)
            .limit(limit)
        )
    )


def acknowledge_notification(
    session: Session, event_id: UUID | str, admin_id: int, admin_ids: Collection[int]
) -> None:
    event = session.scalar(
        select(NodeRotationEvent)
        .where(NodeRotationEvent.id == _uuid(event_id))
        .with_for_update()
    )
    if event is None:
        raise NotFound("rotation event not found")
    if admin_id not in admin_ids:
        raise InvalidTransition("notification recipient is not configured")
    event.delivered_admin_ids = sorted({*event.delivered_admin_ids, admin_id})
    event.notification_pending = not set(admin_ids).issubset(event.delivered_admin_ids)
    session.commit()


def defer_notification(
    session: Session, event_id: UUID | str, delay_seconds: int = 60
) -> None:
    session.execute(
        update(NodeRotationEvent)
        .where(NodeRotationEvent.id == _uuid(event_id))
        .values(
            notification_attempts=NodeRotationEvent.notification_attempts + 1,
            notification_available_at=utcnow()
            + timedelta(seconds=max(1, delay_seconds)),
        )
    )
    session.commit()


def quiesce_rotation_node(session: Session, op_id: UUID | str) -> bool:
    """Drain source user commands, then durably prevent further dispatch."""
    repo = RotationRepository(session)
    operation = get_operation(session, op_id)
    repo.lock_node(operation.target_node_id)
    operation = get_operation(session, op_id)
    if operation.stage != "migrating" or not operation.commands_fenced:
        raise InvalidTransition("quiesce requires approved fenced migration")
    pending = session.scalar(
        select(Command.id)
        .where(
            Command.node_id == operation.target_node_id,
            (Command.command_type.like("user.%"))
            | (Command.command_type == "client_configs.get"),
            Command.status.not_in(TERMINAL_COMMAND_STATES),
        )
        .limit(1)
    )
    if pending is not None:
        session.rollback()
        return False
    checkpoint_operation(
        session,
        operation.id,
        {
            "dispatch_fenced": True,
            "runtime_state": {
                "source_assignment_states": operation.runtime_state.get(
                    "source_assignment_states",
                    {
                        str(assignment.id): assignment.actual_status
                        for assignment in session.scalars(
                            select(UserAssignment)
                            .join(
                                InboundInstance,
                                UserAssignment.inbound_instance_id
                                == InboundInstance.id,
                            )
                            .where(InboundInstance.node_id == operation.target_node_id)
                        )
                    },
                )
            },
        },
        expected_stage="migrating",
    )
    return True


def candidate_capabilities_ready(
    session: Session,
    op_id: UUID | str,
    started_after: datetime,
    enabled_instance_ids: Collection[str],
) -> bool:
    operation = get_operation(session, op_id)
    node = session.get(Node, operation.target_node_id)
    if (
        node is None
        or not node.connected
        or node.last_seen is None
        or _aware(node.last_seen) < _aware(started_after)
    ):
        return False
    report = session.scalar(
        select(NodeReport).where(
            NodeReport.node_id == node.id, NodeReport.report_type == "capability_report"
        )
    )
    if report is None or _aware(report.observed_at) < _aware(started_after):
        return False
    ready = {
        item.get("instance_id")
        for item in report.payload.get("inbound_instances", [])
        if item.get("status") == "ready"
    }
    return bool(enabled_instance_ids) and set(enabled_instance_ids).issubset(ready)


def apply_rotation_migration(
    session: Session,
    op_id: UUID | str,
    enabled_instance_ids: Collection[str],
    *,
    config_cipher: ConfigCipher | None = None,
    public_url: str = "https://core.example",
    command_deadline_seconds: int = 3600,
    started_after: datetime | None = None,
) -> NodeRotation | None:
    """Publish candidate capabilities and replay current desired truth to same Node."""
    repo = RotationRepository(session)
    operation = get_operation(session, op_id)
    repo.lock_node(operation.target_node_id)
    operation = get_operation(session, op_id)
    if operation.stage != "migrating" or not operation.approved_by:
        raise InvalidTransition("migration publication requires test approval")
    if operation.migration_applied_at:
        return operation
    if not operation.dispatch_fenced:
        raise InvalidTransition("source commands must be drained and dispatch fenced")
    ids = set(enabled_instance_ids)
    if not ids or not all(isinstance(item, str) and item for item in ids):
        raise InvalidTransition("migration needs explicit inbound instance IDs")
    boundary = started_after or operation.migration_started_at
    if boundary is None or not candidate_capabilities_ready(
        session, op_id, boundary, ids
    ):
        session.rollback()
        return None
    inbounds = list(
        session.scalars(
            select(InboundInstance).where(
                InboundInstance.node_id == operation.target_node_id
            )
        )
    )
    selected = [item for item in inbounds if item.instance_id in ids]
    if {item.instance_id for item in selected} != ids or any(
        item.runtime_status != "ready" for item in selected
    ):
        raise InvalidTransition("candidate capability report is not ready")
    for inbound in inbounds:
        inbound.status = inbound.instance_id in ids
        if not inbound.status:
            inbound.runtime_status = "offline"
    pending = list(
        session.scalars(
            select(Command).where(
                Command.node_id == operation.target_node_id,
                Command.command_type.like("user.%"),
                Command.status.not_in(TERMINAL_COMMAND_STATES),
            )
        )
    )
    if pending:
        raise InvalidTransition("source commands are still pending")
    operation.commands_fenced = False
    operation.dispatch_fenced = False
    operation.migration_applied_at = utcnow()
    session.flush()
    core = CoreService(
        session,
        public_url=public_url,
        config_cipher=config_cipher,
        command_deadline_seconds=command_deadline_seconds,
    )  # type: ignore[arg-type]
    node = session.get(Node, operation.target_node_id)
    users = list(session.scalars(select(Subscription).order_by(Subscription.id)))
    readbacks = []
    for user in users:
        if user.status not in {"active", "suspended", "deleting", "deleted"}:
            continue
        desired = (
            "active"
            if user.status == "active"
            else "suspended"
            if user.status == "suspended"
            else "deleted"
        )
        for inbound in selected:
            assignment = session.scalar(
                select(UserAssignment).where(
                    UserAssignment.subscription_id == user.id,
                    UserAssignment.subscription_generation == user.generation,
                    UserAssignment.inbound_instance_id == inbound.id,
                )
            )
            allowed = core._profile_allowed(user.access_tier, inbound.profile)
            if not allowed and assignment is None:
                continue
            target_status = desired if allowed or desired == "deleted" else "suspended"
            unchanged = (
                assignment is not None
                and assignment.actual_status == target_status
                and operation.runtime_state.get("original_entitlements", {}).get(
                    str(user.id)
                )
                == _entitlement_fingerprint(user)
            )
            if unchanged and target_status == "deleted":
                continue
            missing = assignment is None
            if assignment is None:
                assignment = UserAssignment(
                    subscription_id=user.id,
                    subscription_generation=user.generation,
                    inbound_instance_id=inbound.id,
                    desired_status=target_status,
                    actual_status="pending",
                    desired_revision=node.desired_revision,
                )
                session.add(assignment)
            node.desired_revision += 1
            assignment.desired_status = target_status
            assignment.desired_revision = node.desired_revision
            if unchanged:
                # A copied client may contain intentional panel edits. GET must
                # not turn an existing disabled client back on via POST /users.
                command = core._queue_command(
                    node, user, "client_configs.get", [inbound.instance_id], None
                )
                readbacks.append(command.id)
            else:
                assignment.actual_status = "pending"
                kind = {
                    "active": "user.upsert",
                    "suspended": "user.disable",
                    "deleted": "user.delete",
                }[target_status]
                if missing and target_status == "suspended":
                    core._queue_command(
                        node,
                        user,
                        "user.upsert",
                        [inbound.instance_id],
                        {
                            "user_id": user.id,
                            "user_generation": user.generation,
                            "enabled": True,
                            "expires_at": timestamp(user.expires_at)
                            if user.expires_at
                            else None,
                            "labels": {},
                        },
                    )
                core._queue_command(
                    node,
                    user,
                    kind,
                    [inbound.instance_id],
                    {
                        "user_id": user.id,
                        "user_generation": user.generation,
                        "enabled": True,
                        "expires_at": timestamp(user.expires_at)
                        if user.expires_at
                        else None,
                        "labels": {},
                    }
                    if kind == "user.upsert"
                    else None,
                    tombstone_generation=target_status == "deleted",
                )
    operation.runtime_state = {
        **operation.runtime_state,
        "preserved_readback_ids": readbacks,
    }
    session.flush()
    return checkpoint_operation(
        session,
        operation.id,
        {"migration_applied_at": operation.migration_applied_at},
        expected_stage="migrating",
    )


def restore_rotation_node(session: Session, op_id: UUID | str) -> NodeRotation:
    """Undo publication after runtime stops candidate and restores source."""
    repo = RotationRepository(session)
    operation = get_operation(session, op_id)
    repo.lock_node(operation.target_node_id)
    operation = get_operation(session, op_id)
    if operation.stage not in {"cleanup", "rolling_back", "failed"}:
        raise InvalidTransition("source restoration requires recovery stage")
    state = operation.runtime_state
    if state.get("source_database_restored") or "original_inbounds" not in state:
        return operation
    inbounds = list(
        session.scalars(
            select(InboundInstance).where(
                InboundInstance.node_id == operation.target_node_id
            )
        )
    )
    original = state["original_inbounds"]
    for inbound in inbounds:
        inbound.status = bool(original.get(inbound.instance_id, False))
        inbound.runtime_status = (
            state.get("original_runtime_statuses", {}).get(inbound.instance_id, "ready")
            if inbound.status
            else "offline"
        )
    assignments = list(
        session.scalars(
            select(UserAssignment).where(
                UserAssignment.inbound_instance_id.in_([item.id for item in inbounds]),
            )
        )
    )
    for assignment in assignments:
        assignment.actual_status = state.get("source_assignment_states", {}).get(
            str(assignment.id), "pending"
        )
    for config in session.scalars(
        select(ClientConfig).where(
            ClientConfig.assignment_id.in_([item.id for item in assignments])
        )
    ):
        config.published = config.id in state["original_config_ids"]
    for command in session.scalars(
        select(Command).where(
            Command.node_id == operation.target_node_id,
            Command.command_type.like("user.%")
            | Command.id.in_(state.get("preserved_readback_ids", [])),
            Command.status.not_in(TERMINAL_COMMAND_STATES),
        )
    ):
        command.status = "expired"
        command.result = {"error": {"code": "ROTATION_ROLLBACK_SUPERSEDED"}}
        session.execute(
            update(CommandOutbox)
            .where(CommandOutbox.command_id == command.id)
            .values(status="completed")
        )
    operation.commands_fenced = False
    operation.dispatch_fenced = False
    operation.runtime_state = {**state, "source_database_restored": True}
    session.flush()
    service = CoreService(
        session, public_url="https://core.example", config_cipher=None
    )  # type: ignore[arg-type]
    for user in session.scalars(select(Subscription).order_by(Subscription.id)):
        if user.status not in {"active", "suspended", "deleting", "deleted"}:
            continue
        desired = (
            "active"
            if user.status == "active"
            else "suspended"
            if user.status == "suspended"
            else "deleted"
        )
        for inbound in inbounds:
            if not inbound.status:
                continue
            assignment = next(
                (
                    item
                    for item in assignments
                    if item.subscription_id == user.id
                    and item.subscription_generation == user.generation
                    and item.inbound_instance_id == inbound.id
                ),
                None,
            )
            eligible = service._profile_allowed(user.access_tier, inbound.profile)
            if assignment is None and not eligible:
                continue
            target = desired if eligible or desired == "deleted" else "suspended"
            if (
                assignment
                and assignment.actual_status == target
                and state.get("original_entitlements", {}).get(str(user.id))
                == _entitlement_fingerprint(user)
            ):
                assignment.desired_status = target
                continue
            node = session.get(Node, operation.target_node_id)
            node.desired_revision += 1
            if assignment is None:
                assignment = UserAssignment(
                    subscription_id=user.id,
                    subscription_generation=user.generation,
                    inbound_instance_id=inbound.id,
                    actual_status="pending",
                    desired_status=target,
                    desired_revision=node.desired_revision,
                )
                session.add(assignment)
            assignment.desired_status = target
            assignment.desired_revision = node.desired_revision
            kind = {
                "active": "user.upsert",
                "suspended": "user.disable",
                "deleted": "user.delete",
            }[target]
            service._queue_command(
                node,
                user,
                kind,
                [inbound.instance_id],
                {
                    "user_id": user.id,
                    "user_generation": user.generation,
                    "enabled": True,
                    "expires_at": timestamp(user.expires_at)
                    if user.expires_at
                    else None,
                    "labels": {},
                }
                if kind == "user.upsert"
                else None,
                tombstone_generation=target == "deleted",
            )
    session.flush()
    return checkpoint_operation(
        session, operation.id, {}, expected_stage=operation.stage
    )


def rotation_readiness(
    session: Session,
    op_id: UUID | str,
    started_after: datetime,
    *,
    config_cipher: ConfigCipher | None = None,
) -> bool:
    operation = get_operation(session, op_id)
    if (
        operation.stage != "migrating"
        or not operation.migration_applied_at
        or operation.commands_fenced
        or operation.dispatch_fenced
    ):
        return False
    if not _preserved_readbacks_ready(session, operation, config_cipher):
        return False
    node = session.get(Node, operation.target_node_id)
    boundary = max(_aware(started_after), _aware(operation.migration_applied_at))
    if (
        node is None
        or not node.connected
        or node.last_seen is None
        or _aware(node.last_seen) < boundary
    ):
        return False
    report = session.scalar(
        select(NodeReport).where(
            NodeReport.node_id == node.id, NodeReport.report_type == "capability_report"
        )
    )
    if report is None or _aware(report.observed_at) < _aware(started_after):
        return False
    inbounds = list(
        session.scalars(
            select(InboundInstance).where(
                InboundInstance.node_id == node.id,
                InboundInstance.status.is_(True),
                InboundInstance.runtime_status == "ready",
            )
        )
    )
    if not inbounds:
        return False
    pending = session.scalar(
        select(Command.id)
        .where(
            Command.node_id == node.id,
            Command.command_type.like("user.%"),
            Command.status.not_in(TERMINAL_COMMAND_STATES),
        )
        .limit(1)
    )
    if pending is not None:
        return False
    users = list(
        session.scalars(
            select(Subscription).where(
                Subscription.status.in_(["active", "suspended", "deleting"])
            )
        )
    )
    for user in users:
        desired = (
            "active"
            if user.status == "active"
            else "suspended"
            if user.status == "suspended"
            else "deleted"
        )
        eligible = [
            item
            for item in inbounds
            if CoreService._profile_allowed(user.access_tier, item.profile)
        ]
        if desired == "active" and not eligible:
            return False
        for inbound in eligible:
            assignment = session.scalar(
                select(UserAssignment).where(
                    UserAssignment.subscription_id == user.id,
                    UserAssignment.subscription_generation == user.generation,
                    UserAssignment.inbound_instance_id == inbound.id,
                )
            )
            if (
                assignment is None
                or assignment.desired_status != desired
                or assignment.actual_status != desired
            ):
                return False
            preserved_deleted = (
                desired == "deleted"
                and operation.runtime_state.get("source_assignment_states", {}).get(
                    str(assignment.id)
                )
                == "deleted"
                and operation.runtime_state.get("original_entitlements", {}).get(
                    str(user.id)
                )
                == _entitlement_fingerprint(user)
            )
            # Unchanged deleted assignments deliberately produce no new command.
            # Their frozen source receipt, not a fabricated fresh timestamp,
            # proves that the copied node already had the required state.
            if _aware(assignment.updated_at) < boundary and not preserved_deleted:
                return False
            if (
                desired == "active"
                and session.scalar(
                    select(ClientConfig.id)
                    .where(
                        ClientConfig.assignment_id == assignment.id,
                        ClientConfig.published.is_(True),
                        ClientConfig.produced_revision >= assignment.desired_revision,
                        ClientConfig.updated_at >= boundary,
                    )
                    .limit(1)
                )
                is None
            ):
                return False
    return True


def _preserved_readbacks_ready(session, operation, cipher) -> bool:
    """Accept native GET results without interpreting them as mutations.

    The general result handler records GET's `applied` effect verbatim. Rotation
    owns these command IDs and records their preserved desired status explicitly.
    """
    for identifier in operation.runtime_state.get("preserved_readback_ids", []):
        command = session.get(Command, identifier)
        if command is None or not command.result:
            return False
        payload = command.result
        targets = command.payload["payload"]["target_inbound_instance_ids"]
        for target in targets:
            inbound = session.scalar(
                select(InboundInstance).where(
                    InboundInstance.node_id == operation.target_node_id,
                    InboundInstance.instance_id == target,
                )
            )
            assignment = session.scalar(
                select(UserAssignment).where(
                    UserAssignment.inbound_instance_id == inbound.id,
                    UserAssignment.subscription_id == command.subscription_id,
                    UserAssignment.subscription_generation
                    == command.subscription_generation,
                )
            )
            if assignment is None:
                return False
            if assignment.desired_revision > command.desired_revision:
                continue  # A newer legitimate Core change owns this assignment.
            effects = [
                item
                for item in payload.get("effects", [])
                if item.get("inbound_instance_id") == target
            ]
            if (
                assignment.desired_status == "suspended"
                and command.command_type == "client_configs.get"
                and command.status == "failed"
                and len(effects) == 1
                and effects[0].get("status") == "failed"
                and not effects[0].get("superseded")
                and effects[0].get("error", {}).get("code") == "VALIDATION_FAILED"
                and effects[0].get("error", {}).get("message")
                == "legacy agent returned HTTP 404"
                and effects[0].get("error", {}).get("retryable") is False
            ):
                # Absence already denies access. Do not recreate an unpaid client
                # or discard its historical config just to obtain a GET result.
                assignment.actual_status = "suspended"
                assignment.last_error = None
                assignment.updated_at = utcnow()
                accepted = operation.runtime_state.get(
                    "absent_suspended_readback_ids", []
                )
                if identifier not in accepted:
                    operation.runtime_state = {
                        **operation.runtime_state,
                        "absent_suspended_readback_ids": [*accepted, identifier],
                    }
                continue
            if (
                command.status != "succeeded"
                or not effects
                or effects[0].get("status") != "applied"
                or effects[0].get("superseded")
            ):
                return False
            configs = [
                item
                for item in payload.get("client_configs", [])
                if item.get("inbound_instance_id") == target
            ]
            if not configs:
                return False
            assignment.actual_status = assignment.desired_status
            assignment.updated_at = utcnow()
            if assignment.desired_status != "active":
                continue
            if cipher is None:
                return False
            for item in configs:
                current = session.scalar(
                    select(ClientConfig).where(
                        ClientConfig.assignment_id == assignment.id,
                        ClientConfig.content_hash == item["content_hash"],
                    )
                )
                for previous in session.scalars(
                    select(ClientConfig).where(
                        ClientConfig.assignment_id == assignment.id,
                    )
                ):
                    previous.published = False
                if current is None:
                    current = ClientConfig(
                        assignment_id=assignment.id,
                        config_type=item["config_type"],
                        media_type=item["media_type"],
                        content=cipher.encrypt(item["content"]),
                        content_hash=item["content_hash"],
                        produced_revision=command.desired_revision,
                    )
                    session.add(current)
                current.published = True
                current.produced_revision = command.desired_revision
                current.updated_at = utcnow()
    session.flush()
    return True

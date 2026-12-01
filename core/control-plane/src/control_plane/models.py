from __future__ import annotations

from datetime import UTC, datetime
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import (
    JSON,
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    Uuid,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship, synonym

from .database import Base

BIGINT_ID = BigInteger().with_variant(Integer(), "sqlite")


def utcnow() -> datetime:
    return datetime.now(UTC)


class TimestampMixin:
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False
    )


class User(TimestampMixin, Base):
    __tablename__ = "users"
    __table_args__ = (Index("ix_users_telegram_id", "telegram_id"),)

    id: Mapped[int] = mapped_column(BIGINT_ID, primary_key=True, autoincrement=True)
    telegram_id: Mapped[int | None] = mapped_column(BigInteger, unique=True)

    subscriptions: Mapped[list[Subscription]] = relationship(
        back_populates="user", cascade="all, delete-orphan"
    )


class Subscription(TimestampMixin, Base):
    __tablename__ = "subscriptions"
    __table_args__ = (
        Index("ix_subscriptions_active_expiry", "status", "expires_at"),
        Index("ix_subscriptions_family_kind", "kind", "id"),
        Index(
            "uq_subscriptions_active_family_owner_label",
            "family_owner_telegram_id",
            "family_label",
            unique=True,
            postgresql_where=text("kind = 'family' AND status = 'active'"),
            sqlite_where=text("kind = 'family' AND status = 'active'"),
        ),
        Index(
            "ix_subscriptions_family_owner",
            "family_owner_telegram_id",
            "id",
            postgresql_where=text("kind = 'family'"),
            sqlite_where=text("kind = 'family'"),
        ),
        CheckConstraint(
            "family_owner_telegram_id IS NULL OR "
            "(kind = 'family' AND family_owner_telegram_id > 0)",
            name="ck_subscriptions_family_owner",
        ),
        CheckConstraint(
            "(kind = 'regular' AND family_label IS NULL) OR "
            "(kind = 'family' AND family_label IS NOT NULL "
            "AND expires_at IS NULL AND access_tier = 'regions')",
            name="ck_subscriptions_family_policy",
        ),
    )

    id: Mapped[int] = mapped_column(BIGINT_ID, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    status: Mapped[str] = mapped_column(String(16), default="active", nullable=False)
    generation: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    access_tier: Mapped[str] = mapped_column(
        String(16), default="regions", nullable=False
    )
    kind: Mapped[str] = mapped_column(String(16), default="regular", nullable=False)
    family_label: Mapped[str | None] = mapped_column(String(80))
    family_owner_telegram_id: Mapped[int | None] = mapped_column(BigInteger)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    suspended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    deletion_due_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    user: Mapped[User] = relationship(back_populates="subscriptions")
    token: Mapped[SubscriptionToken] = relationship(
        back_populates="subscription", uselist=False, cascade="all, delete-orphan"
    )


class SubscriptionToken(TimestampMixin, Base):
    __tablename__ = "subscription_tokens"

    id: Mapped[int] = mapped_column(BIGINT_ID, primary_key=True, autoincrement=True)
    subscription_id: Mapped[int] = mapped_column(
        ForeignKey("subscriptions.id", ondelete="CASCADE"), unique=True, nullable=False
    )
    token_hash: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    encrypted_token: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(16), default="active", nullable=False)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    subscription: Mapped[Subscription] = relationship(back_populates="token")


class IdempotencyRecord(TimestampMixin, Base):
    __tablename__ = "idempotency_records"

    key: Mapped[str] = mapped_column(String(128), primary_key=True)
    operation: Mapped[str] = mapped_column(String(64), nullable=False)
    subscription_id: Mapped[int] = mapped_column(
        ForeignKey("subscriptions.id", ondelete="CASCADE"), nullable=False
    )
    encrypted_token: Mapped[str] = mapped_column(Text, nullable=False)


class Node(TimestampMixin, Base):
    __tablename__ = "nodes"

    @property
    def role(self) -> str:
        if self.rotation_id is not None:
            return "rotation_test"
        return "subscription_edge" if self.pool == "subscription-edge" else "vpn"

    id: Mapped[int] = mapped_column(BIGINT_ID, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(63), unique=True, nullable=False)
    pool: Mapped[str | None] = mapped_column(String(63))
    rotation_id: Mapped[UUID | None] = mapped_column(Uuid(), unique=True, index=True)
    status: Mapped[str] = mapped_column(String(16), default="active", nullable=False)
    desired_revision: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    applied_revision: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    last_seen: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    connected: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    capability_hash: Mapped[str | None] = mapped_column(String(71))
    capabilities: Mapped[dict[str, Any]] = mapped_column(
        JSON, default=dict, nullable=False
    )
    versions: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)


class NodeCredential(TimestampMixin, Base):
    __tablename__ = "node_credentials"

    id: Mapped[int] = mapped_column(BIGINT_ID, primary_key=True, autoincrement=True)
    node_id: Mapped[int] = mapped_column(
        ForeignKey("nodes.id", ondelete="CASCADE"), nullable=False
    )
    fingerprint: Mapped[str] = mapped_column(String(71), unique=True, nullable=False)
    serial: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    not_before: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
    not_after: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class EnrollmentToken(TimestampMixin, Base):
    __tablename__ = "enrollment_tokens"

    id: Mapped[int] = mapped_column(BIGINT_ID, primary_key=True, autoincrement=True)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    requested_name: Mapped[str] = mapped_column(String(63), nullable=False)
    pool: Mapped[str | None] = mapped_column(String(63))
    rotation_id: Mapped[UUID | None] = mapped_column(Uuid(), unique=True, index=True)
    expires_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
    consumed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    request_nonce: Mapped[str | None] = mapped_column(String(128))
    csr_hash: Mapped[str | None] = mapped_column(String(64))
    response: Mapped[dict[str, Any] | None] = mapped_column(JSON)


class InboundInstance(TimestampMixin, Base):
    __tablename__ = "inbound_instances"
    __table_args__ = (UniqueConstraint("node_id", "instance_id"),)

    id: Mapped[int] = mapped_column(BIGINT_ID, primary_key=True, autoincrement=True)
    node_id: Mapped[int] = mapped_column(
        ForeignKey("nodes.id", ondelete="CASCADE"), nullable=False
    )
    name: Mapped[str] = mapped_column(String(256), default="", nullable=False)
    status: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    order_id: Mapped[int] = mapped_column(Integer, nullable=False)
    instance_id: Mapped[str] = mapped_column(String(128), nullable=False)
    inbound_type: Mapped[str] = mapped_column(String(128), nullable=False)
    profile: Mapped[str] = mapped_column(String(128), nullable=False)
    adapter: Mapped[str] = mapped_column(String(128), nullable=False)
    runtime_status: Mapped[str] = mapped_column(String(16), nullable=False)
    operations: Mapped[list[str]] = mapped_column(JSON, default=list, nullable=False)
    manifest: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)


class UserAssignment(TimestampMixin, Base):
    __tablename__ = "user_assignments"
    __table_args__ = (
        UniqueConstraint(
            "subscription_id", "subscription_generation", "inbound_instance_id"
        ),
        Index("ix_assignments_reconcile", "desired_status", "actual_status"),
    )

    id: Mapped[int] = mapped_column(BIGINT_ID, primary_key=True, autoincrement=True)
    subscription_id: Mapped[int] = mapped_column(
        ForeignKey("subscriptions.id", ondelete="CASCADE"), nullable=False
    )
    subscription_generation: Mapped[int] = mapped_column(Integer, nullable=False)
    user_id = synonym("subscription_id")
    user_generation = synonym("subscription_generation")
    inbound_instance_id: Mapped[int] = mapped_column(
        ForeignKey("inbound_instances.id", ondelete="CASCADE"), nullable=False
    )
    desired_status: Mapped[str] = mapped_column(String(16), nullable=False)
    actual_status: Mapped[str] = mapped_column(
        String(16), default="pending", nullable=False
    )
    desired_revision: Mapped[int] = mapped_column(Integer, nullable=False)
    last_error: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    last_attempt_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class ClientConfig(TimestampMixin, Base):
    __tablename__ = "client_configs"
    __table_args__ = (UniqueConstraint("assignment_id", "content_hash"),)

    id: Mapped[int] = mapped_column(BIGINT_ID, primary_key=True, autoincrement=True)
    assignment_id: Mapped[int] = mapped_column(
        ForeignKey("user_assignments.id", ondelete="CASCADE"), nullable=False
    )
    config_type: Mapped[str] = mapped_column(String(64), nullable=False)
    media_type: Mapped[str] = mapped_column(String(128), nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    content_hash: Mapped[str] = mapped_column(String(71), nullable=False)
    produced_revision: Mapped[int] = mapped_column(Integer, nullable=False)
    published: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)


class Command(TimestampMixin, Base):
    __tablename__ = "commands"
    __table_args__ = (
        Index("ix_commands_retry", "status", "available_at"),
        Index(
            "ix_commands_subscription_replica",
            "node_id",
            "subscription_id",
            "command_type",
            "id",
        ),
    )

    id: Mapped[int] = mapped_column(BIGINT_ID, primary_key=True, autoincrement=True)
    node_id: Mapped[int] = mapped_column(
        ForeignKey("nodes.id", ondelete="CASCADE"), nullable=False
    )
    subscription_id: Mapped[int | None] = mapped_column(
        ForeignKey("subscriptions.id", ondelete="CASCADE")
    )
    subscription_generation: Mapped[int | None] = mapped_column(Integer)
    user_id = synonym("subscription_id")
    user_generation = synonym("subscription_generation")
    command_type: Mapped[str] = mapped_column(String(64), nullable=False)
    desired_revision: Mapped[int] = mapped_column(Integer, nullable=False)
    payload: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    status: Mapped[str] = mapped_column(String(16), default="queued", nullable=False)
    attempt_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    available_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, nullable=False
    )
    deadline: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    result: Mapped[dict[str, Any] | None] = mapped_column(JSON)


class CommandOutbox(TimestampMixin, Base):
    __tablename__ = "command_outbox"
    __table_args__ = (
        Index("ix_command_outbox_ready", "status", "available_at", "command_id"),
    )

    id: Mapped[int] = mapped_column(BIGINT_ID, primary_key=True, autoincrement=True)
    command_id: Mapped[int] = mapped_column(
        ForeignKey("commands.id", ondelete="CASCADE"), unique=True, nullable=False
    )
    status: Mapped[str] = mapped_column(String(16), default="pending", nullable=False)
    attempt_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    available_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, nullable=False
    )
    delivered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class RefreshJob(TimestampMixin, Base):
    __tablename__ = "refresh_jobs"

    id: Mapped[int] = mapped_column(BIGINT_ID, primary_key=True, autoincrement=True)
    scope: Mapped[str] = mapped_column(String(16), nullable=False)
    actor_telegram_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    status: Mapped[str] = mapped_column(String(16), default="queued", nullable=False)
    active_slot: Mapped[bool | None] = mapped_column(Boolean, unique=True)
    target_subscription_ids: Mapped[list[int]] = mapped_column(JSON, nullable=False)
    command_ids: Mapped[list[int]] = mapped_column(JSON, nullable=False)
    replica_confirmed_ids: Mapped[list[int]] = mapped_column(JSON, nullable=False)
    skipped_subscription_ids: Mapped[list[int]] = mapped_column(JSON, nullable=False)
    replica_cursor: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    next_index: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    skipped: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    node_succeeded: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    failure_reason: Mapped[str | None] = mapped_column(String(128))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class NodeRotation(TimestampMixin, Base):
    __tablename__ = "node_rotations"
    __table_args__ = (
        CheckConstraint(
            "stage IN ('confirmation','queued','provisioning','awaiting_test',"
            "'migrating','switched','waiting_retirement','complete','cleanup',"
            "'rejected','cancelled','failed','rolling_back')",
            name="ck_rotation_stage",
        ),
        CheckConstraint(
            "(stage IN ('complete','rejected','cancelled') AND active_slot IS NULL) OR "
            "(stage NOT IN ('complete','rejected','cancelled') AND "
            "active_slot IS NOT NULL AND active_slot = source_name)",
            name="ck_rotation_active_slot",
        ),
        CheckConstraint(
            "test_subscription_url IS NULL OR test_subscription_url LIKE 'fernet:v1:%'",
            name="ck_rotation_preview_encrypted",
        ),
        CheckConstraint(
            "old_retirement_mode IN ('manual','managed')",
            name="ck_rotation_retirement_mode",
        ),
        CheckConstraint(
            "version >= 1 AND attempt_count >= 0", name="ck_rotation_version"
        ),
        Index("ix_node_rotations_source_created", "source_name", "created_at"),
    )

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, default=uuid4)
    target_node_id: Mapped[int] = mapped_column(ForeignKey("nodes.id"), nullable=False)
    source_name: Mapped[str] = mapped_column(String(63), nullable=False)
    stage: Mapped[str] = mapped_column(
        String(32), default="confirmation", nullable=False
    )
    active_slot: Mapped[str | None] = mapped_column(String(63), unique=True)
    actor_admin_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    approved_by: Mapped[int | None] = mapped_column(BigInteger)
    rejected_by: Mapped[int | None] = mapped_column(BigInteger)
    cancelled_by: Mapped[int | None] = mapped_column(BigInteger)
    candidate_id: Mapped[str | None] = mapped_column(String(128))
    candidate_ip: Mapped[str | None] = mapped_column(String(45))
    test_hostname: Mapped[str | None] = mapped_column(String(253))
    test_subscription_url: Mapped[str | None] = mapped_column(Text)
    old_server_id: Mapped[str | None] = mapped_column(String(128))
    old_server_ip: Mapped[str | None] = mapped_column(String(45))
    old_provider: Mapped[str | None] = mapped_column(String(63))
    old_retirement_mode: Mapped[str] = mapped_column(
        String(16), default="manual", nullable=False
    )
    selected_network: Mapped[str | None] = mapped_column(String(63))
    attempted_networks: Mapped[list[str]] = mapped_column(
        JSON, default=list, nullable=False
    )
    switched_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    retirement_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    cleanup_completed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True)
    )
    test_cleanup_completed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True)
    )
    old_retired_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    rollback_completed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True)
    )
    failed_stage: Mapped[str | None] = mapped_column(String(32))
    failure_code: Mapped[str | None] = mapped_column(String(64))
    attempt_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    next_attempt_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    runtime_state: Mapped[dict[str, Any]] = mapped_column(
        JSON, default=dict, nullable=False
    )
    commands_fenced: Mapped[bool] = mapped_column(
        Boolean, default=False, nullable=False
    )
    dispatch_fenced: Mapped[bool] = mapped_column(
        Boolean, default=False, nullable=False
    )
    migration_applied_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True)
    )
    migration_started_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True)
    )
    retry_of_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("node_rotations.id"), unique=True
    )
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class NodeRotationEvent(Base):
    __tablename__ = "node_rotation_events"
    __table_args__ = (
        UniqueConstraint("operation_id", "sequence", name="uq_rotation_event_sequence"),
        Index(
            "ix_rotation_events_pending",
            "notification_pending",
            "notification_available_at",
        ),
    )

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, default=uuid4)
    operation_id: Mapped[UUID] = mapped_column(
        ForeignKey("node_rotations.id", ondelete="CASCADE"), nullable=False
    )
    sequence: Mapped[int] = mapped_column(Integer, nullable=False)
    event_type: Mapped[str] = mapped_column(String(32), nullable=False)
    stage: Mapped[str] = mapped_column(String(32), nullable=False)
    notification_pending: Mapped[bool] = mapped_column(
        Boolean, default=True, nullable=False
    )
    delivered_admin_ids: Mapped[list[int]] = mapped_column(
        JSON, default=list, nullable=False
    )
    notification_attempts: Mapped[int] = mapped_column(
        Integer, default=0, nullable=False
    )
    notification_available_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, nullable=False
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, nullable=False
    )


class NodeReport(TimestampMixin, Base):
    __tablename__ = "node_reports"
    __table_args__ = (UniqueConstraint("node_id", "report_type"),)

    id: Mapped[int] = mapped_column(BIGINT_ID, primary_key=True, autoincrement=True)
    node_id: Mapped[int] = mapped_column(
        ForeignKey("nodes.id", ondelete="CASCADE"), nullable=False
    )
    report_type: Mapped[str] = mapped_column(String(32), nullable=False)
    sequence: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    report_hash: Mapped[str | None] = mapped_column(String(71))
    payload: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    observed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, nullable=False
    )


class TrafficCounter(TimestampMixin, Base):
    __tablename__ = "traffic_counters"
    __table_args__ = (UniqueConstraint("subscription_id", "inbound_instance_id"),)

    id: Mapped[int] = mapped_column(BIGINT_ID, primary_key=True, autoincrement=True)
    subscription_id: Mapped[int] = mapped_column(
        ForeignKey("subscriptions.id", ondelete="CASCADE"), nullable=False
    )
    user_id = synonym("subscription_id")
    inbound_instance_id: Mapped[int] = mapped_column(
        ForeignKey("inbound_instances.id", ondelete="CASCADE"), nullable=False
    )
    last_upload_bytes: Mapped[int] = mapped_column(
        BigInteger, default=0, nullable=False
    )
    last_download_bytes: Mapped[int] = mapped_column(
        BigInteger, default=0, nullable=False
    )
    upload_bytes: Mapped[int] = mapped_column(BigInteger, default=0, nullable=False)
    download_bytes: Mapped[int] = mapped_column(BigInteger, default=0, nullable=False)


class AuditLog(Base):
    __tablename__ = "audit_log"

    id: Mapped[int] = mapped_column(BIGINT_ID, primary_key=True, autoincrement=True)
    actor: Mapped[str] = mapped_column(String(128), nullable=False)
    operation: Mapped[str] = mapped_column(String(128), nullable=False)
    target_type: Mapped[str] = mapped_column(String(64), nullable=False)
    target_id: Mapped[str] = mapped_column(String(128), nullable=False)
    before: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    after: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, nullable=False
    )

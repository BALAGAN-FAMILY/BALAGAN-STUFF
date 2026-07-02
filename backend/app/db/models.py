import uuid
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    Enum as SAEnum,
    ForeignKey,
    Identity,
    Index,
    Integer,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID as PG_UUID
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from app.domain.enums import (
    JobOperation,
    JobStatus,
    PaymentProvider,
    PaymentStatus,
    SubscriptionStatus,
)


class Base(DeclarativeBase):
    pass


# ---------------------------------------------------------------------------
# users
# ---------------------------------------------------------------------------

class User(Base):
    __tablename__ = "users"

    id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True), primary_key=True, server_default=func.gen_random_uuid()
    )
    telegram_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    username: Mapped[str | None] = mapped_column(Text)
    full_name: Mapped[str | None] = mapped_column(Text)
    is_banned: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("FALSE"))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    __table_args__ = (
        UniqueConstraint("telegram_id", name="uq_users_telegram_id"),
        Index("idx_users_telegram_id", "telegram_id"),
    )


# ---------------------------------------------------------------------------
# plans
# ---------------------------------------------------------------------------

class Plan(Base):
    __tablename__ = "plans"

    id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True), primary_key=True, server_default=func.gen_random_uuid()
    )
    code: Mapped[str] = mapped_column(Text, nullable=False)
    display_name: Mapped[str] = mapped_column(Text, nullable=False)
    duration_days: Mapped[int] = mapped_column(Integer, nullable=False)
    price_kopecks: Mapped[int] = mapped_column(Integer, nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("TRUE"))
    sort_order: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    __table_args__ = (
        UniqueConstraint("code", name="uq_plans_code"),
        CheckConstraint("duration_days > 0", name="chk_plans_duration"),
        CheckConstraint("price_kopecks > 0", name="chk_plans_price"),
    )


# ---------------------------------------------------------------------------
# subscriptions
# ---------------------------------------------------------------------------

_ENUM_VALUES = lambda x: [e.value for e in x]  # noqa: E731

_subscription_status_type = SAEnum(
    SubscriptionStatus,
    name="subscription_status",
    native_enum=True,
    values_callable=_ENUM_VALUES,
)


class Subscription(Base):
    __tablename__ = "subscriptions"

    id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True), primary_key=True, server_default=func.gen_random_uuid()
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False,
    )
    plan_id: Mapped[uuid.UUID | None] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("plans.id", ondelete="RESTRICT"),
    )
    status: Mapped[SubscriptionStatus] = mapped_column(
        _subscription_status_type,
        nullable=False,
        server_default=text("'active'"),
    )
    started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    __table_args__ = (
        Index(
            "uq_subscriptions_one_active",
            "user_id",
            unique=True,
            postgresql_where=text("status = 'active'"),
        ),
        Index("idx_subscriptions_user_id", "user_id"),
        Index("idx_subscriptions_status", "status"),
        Index(
            "idx_subscriptions_expires",
            "expires_at",
            postgresql_where=text("status = 'active'"),
        ),
    )


# ---------------------------------------------------------------------------
# payments
# ---------------------------------------------------------------------------

_payment_provider_type = SAEnum(
    PaymentProvider,
    name="payment_provider",
    native_enum=True,
    values_callable=_ENUM_VALUES,
)

_payment_status_type = SAEnum(
    PaymentStatus,
    name="payment_status",
    native_enum=True,
    values_callable=_ENUM_VALUES,
)


class Payment(Base):
    __tablename__ = "payments"

    id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True), primary_key=True, server_default=func.gen_random_uuid()
    )
    inv_id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), nullable=False)
    user_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False,
    )
    subscription_id: Mapped[uuid.UUID | None] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("subscriptions.id", ondelete="SET NULL"),
    )
    plan_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("plans.id", ondelete="RESTRICT"),
        nullable=False,
    )
    provider: Mapped[PaymentProvider] = mapped_column(_payment_provider_type, nullable=False)
    status: Mapped[PaymentStatus] = mapped_column(
        _payment_status_type, nullable=False, server_default=text("'pending'")
    )
    amount_kopecks: Mapped[int] = mapped_column(Integer, nullable=False)
    currency: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'RUB'"))
    idempotency_key: Mapped[str] = mapped_column(Text, nullable=False)
    provider_payment_id: Mapped[str | None] = mapped_column(Text)
    meta: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    __table_args__ = (
        UniqueConstraint("idempotency_key", name="uq_payments_idempotency"),
        UniqueConstraint("inv_id", name="uq_payments_inv_id"),
        CheckConstraint("amount_kopecks >= 0", name="chk_payments_amount"),
        Index("idx_payments_user_id", "user_id"),
        Index("idx_payments_status", "status"),
        Index("idx_payments_inv_id", "inv_id"),
    )


# ---------------------------------------------------------------------------
# payment_events
# ---------------------------------------------------------------------------

class PaymentEvent(Base):
    __tablename__ = "payment_events"

    id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True), primary_key=True, server_default=func.gen_random_uuid()
    )
    payment_id: Mapped[uuid.UUID | None] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("payments.id", ondelete="SET NULL"),
    )
    provider: Mapped[str] = mapped_column(Text, nullable=False)
    event_type: Mapped[str] = mapped_column(Text, nullable=False)
    provider_event_id: Mapped[str | None] = mapped_column(Text)
    raw_payload: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    received_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    __table_args__ = (
        UniqueConstraint(
            "provider", "provider_event_id", name="uq_payment_events_provider_event"
        ),
        Index("idx_payment_events_payment_id", "payment_id"),
    )


# ---------------------------------------------------------------------------
# vpn_nodes
# ---------------------------------------------------------------------------

class VpnNode(Base):
    __tablename__ = "vpn_nodes"

    id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True), primary_key=True, server_default=func.gen_random_uuid()
    )
    name: Mapped[str] = mapped_column(Text, nullable=False)
    display_name: Mapped[str] = mapped_column(Text, nullable=False)
    host: Mapped[str] = mapped_column(Text, nullable=False)
    xray_port: Mapped[int] = mapped_column(Integer, nullable=False)
    panel_url: Mapped[str] = mapped_column(Text, nullable=False)
    panel_inbound_id: Mapped[int] = mapped_column(Integer, nullable=False)
    protocol: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'vless'"))
    transport: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'tcp'"))
    tls_type: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'reality'"))
    reality_pbk: Mapped[str] = mapped_column(Text, nullable=False)
    reality_sid: Mapped[str] = mapped_column(Text, nullable=False)
    reality_sni: Mapped[str] = mapped_column(
        Text, nullable=False, server_default=text("'www.microsoft.com'")
    )
    reality_fp: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'chrome'"))
    flow: Mapped[str] = mapped_column(
        Text, nullable=False, server_default=text("'xtls-rprx-vision'")
    )
    limit_ip: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("2"))
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("TRUE"))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    __table_args__ = (UniqueConstraint("name", name="uq_vpn_nodes_name"),)


# ---------------------------------------------------------------------------
# vpn_clients
# ---------------------------------------------------------------------------

class VpnClient(Base):
    __tablename__ = "vpn_clients"

    id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True), primary_key=True, server_default=func.gen_random_uuid()
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False,
    )
    node_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("vpn_nodes.id", ondelete="RESTRICT"),
        nullable=False,
    )
    xray_uuid: Mapped[str] = mapped_column(Text, nullable=False)
    xray_email: Mapped[str] = mapped_column(Text, nullable=False)
    is_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("TRUE"))
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_synced_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    __table_args__ = (
        UniqueConstraint("user_id", "node_id", name="uq_vpn_clients_user_node"),
        Index("idx_vpn_clients_user_id", "user_id"),
        Index("idx_vpn_clients_node_id", "node_id"),
    )


# ---------------------------------------------------------------------------
# subscription_tokens
# ---------------------------------------------------------------------------

class SubscriptionToken(Base):
    __tablename__ = "subscription_tokens"

    id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True), primary_key=True, server_default=func.gen_random_uuid()
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
    )
    token: Mapped[str] = mapped_column(Text, nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("TRUE"))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    __table_args__ = (
        UniqueConstraint("token", name="uq_subscription_tokens_value"),
        # Partial unique index: один активный токен на пользователя,
        # история старых токенов сохраняется.
        Index(
            "uq_subscription_tokens_active_per_user",
            "user_id",
            unique=True,
            postgresql_where=text("is_active = TRUE"),
        ),
        Index("idx_subscription_tokens_token", "token"),
    )


# ---------------------------------------------------------------------------
# provisioning_jobs
# ---------------------------------------------------------------------------

_job_operation_type = SAEnum(
    JobOperation,
    name="job_operation",
    native_enum=True,
    values_callable=_ENUM_VALUES,
)

_job_status_type = SAEnum(
    JobStatus,
    name="job_status",
    native_enum=True,
    values_callable=_ENUM_VALUES,
)


class ProvisioningJob(Base):
    __tablename__ = "provisioning_jobs"

    id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True), primary_key=True, server_default=func.gen_random_uuid()
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
    )
    node_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("vpn_nodes.id", ondelete="CASCADE"),
        nullable=False,
    )
    operation: Mapped[JobOperation] = mapped_column(_job_operation_type, nullable=False)
    payload: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, server_default=text("'{}'::jsonb")
    )
    status: Mapped[JobStatus] = mapped_column(
        _job_status_type, nullable=False, server_default=text("'pending'")
    )
    priority: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("5"))
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    max_attempts: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("3"))
    scheduled_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(tz=timezone.utc),
        server_default=func.now(),
    )
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    error_message: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    __table_args__ = (
        Index(
            "idx_pjobs_pending",
            "priority",
            "scheduled_at",
            postgresql_where=text("status = 'pending'"),
        ),
        Index(
            "idx_pjobs_stale",
            "started_at",
            postgresql_where=text("status = 'in_progress'"),
        ),
        Index("idx_pjobs_node_status", "node_id", "status"),
        Index("idx_pjobs_user_id", "user_id"),
    )


# ---------------------------------------------------------------------------
# audit_log
# ---------------------------------------------------------------------------

class AuditLog(Base):
    __tablename__ = "audit_log"

    id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True), primary_key=True, server_default=func.gen_random_uuid()
    )
    actor: Mapped[str] = mapped_column(Text, nullable=False)
    action: Mapped[str] = mapped_column(Text, nullable=False)
    entity_type: Mapped[str | None] = mapped_column(Text)
    entity_id: Mapped[uuid.UUID | None] = mapped_column(PG_UUID(as_uuid=True))
    meta: Mapped[dict[str, Any] | None] = mapped_column("metadata", JSONB)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    __table_args__ = (
        Index("idx_audit_log_entity", "entity_type", "entity_id"),
        Index("idx_audit_log_actor", "actor"),
        Index("idx_audit_log_ts", "created_at"),
    )

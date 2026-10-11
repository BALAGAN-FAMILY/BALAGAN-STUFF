"""replace billing identity model with bigint ids and per-user subscriptions

Revision ID: billing_0007
Revises: billing_0006
"""

from collections.abc import Sequence
from pathlib import Path

import sqlalchemy as sa
from alembic import op

revision: str = "billing_0007"
down_revision: str | None = "billing_0006"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    tables = set(inspector.get_table_names())
    if "subscriptions" not in tables:
        op.create_table(
            "subscriptions",
            sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
            sa.Column("telegram_id", sa.BigInteger(), nullable=False),
            sa.Column(
                "status", sa.String(16), nullable=False, server_default="pending"
            ),
            sa.Column("plan_code", sa.String(16), nullable=False),
            sa.Column("subscription_url", sa.Text()),
            sa.Column("issued_at", sa.DateTime(timezone=True)),
            sa.Column("expires_at", sa.DateTime(timezone=True)),
            sa.Column("issued_by", sa.String(16), nullable=False),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
            sa.ForeignKeyConstraint(["plan_code"], ["plans.code"], ondelete="RESTRICT"),
        )
        op.create_index(
            "ix_subscriptions_telegram_id", "subscriptions", ["telegram_id"]
        )
        tables.add("subscriptions")

    # Existing UUID rows cannot be converted without a user-approved data mapping.
    # Refuse that unsafe migration; local development can recreate the empty volume.
    for table in (
        "customers",
        "orders",
        "payment_events",
        "notifications",
        "partners",
        "plans",
        "provision_jobs",
        "subscriptions",
    ):
        if (
            table in tables
            and bind.execute(
                sa.select(sa.literal(1)).select_from(sa.table(table)).limit(1)
            ).first()
        ):
            raise RuntimeError(
                f"billing_0007 requires an empty {table} table to rebuild UUID ids"
            )

    for table in (
        "notifications",
        "payment_events",
        "provision_jobs",
        "orders",
        "subscriptions",
        "customers",
        "partners",
        "plans",
    ):
        if table not in tables:
            continue
        op.drop_table(table)
    if "admin_actions" in tables:
        op.drop_table("admin_actions")

    snapshot = Path(__file__).parents[1] / "snapshots" / "billing_0007.sql"
    op.execute(sa.text(snapshot.read_text(encoding="utf-8")))


def downgrade() -> None:
    raise RuntimeError("billing_0007 is intentionally irreversible")

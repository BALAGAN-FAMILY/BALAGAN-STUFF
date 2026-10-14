"""Persist deduplicated overage alerts and paid reissue jobs.

Revision ID: billing_0017
Revises: billing_0016
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "billing_0017"
down_revision: str | None = "billing_0016"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("notifications", sa.Column("dedup_key", sa.String(128)))
    op.create_unique_constraint(
        "uq_notifications_dedup_key", "notifications", ["dedup_key"]
    )
    op.create_table(
        "subscription_reissues",
        sa.Column("old_subscription_id", sa.BigInteger(), primary_key=True),
        sa.Column("actor_telegram_id", sa.BigInteger(), nullable=False),
        sa.Column("status", sa.String(24), nullable=False),
        sa.Column("replacement_core_subscription_id", sa.BigInteger()),
        sa.Column("replacement_subscription_id", sa.BigInteger()),
        sa.Column("replacement_url", sa.Text()),
        sa.Column("retire_at", sa.DateTime(timezone=True)),
        sa.Column("attempt_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("available_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_error", sa.Text()),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["old_subscription_id"], ["subscriptions.id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["replacement_subscription_id"], ["subscriptions.id"], ondelete="SET NULL"
        ),
    )
    op.create_index(
        "ix_subscription_reissues_work",
        "subscription_reissues",
        ["status", "available_at"],
    )


def downgrade() -> None:
    op.drop_index("ix_subscription_reissues_work", table_name="subscription_reissues")
    op.drop_table("subscription_reissues")
    op.drop_constraint("uq_notifications_dedup_key", "notifications", type_="unique")
    op.drop_column("notifications", "dedup_key")

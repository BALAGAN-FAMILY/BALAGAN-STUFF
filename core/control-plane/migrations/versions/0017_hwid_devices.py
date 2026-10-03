"""Add permanent device block and pseudonymous per-subscription devices.

Revision ID: 0017
Revises: 0016
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0017"
down_revision: str | None = "0016"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "subscriptions", sa.Column("device_blocked_at", sa.DateTime(timezone=True))
    )
    op.create_table(
        "subscription_devices",
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column(
            "subscription_id",
            sa.BigInteger(),
            sa.ForeignKey("subscriptions.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("hwid_digest", sa.String(64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint(
            "subscription_id", "hwid_digest", name="uq_subscription_hwid"
        ),
    )
    op.create_index(
        "ix_subscription_devices_subscription_id",
        "subscription_devices",
        ["subscription_id"],
    )


def downgrade() -> None:
    op.drop_index(
        "ix_subscription_devices_subscription_id", table_name="subscription_devices"
    )
    op.drop_table("subscription_devices")
    op.drop_column("subscriptions", "device_blocked_at")

"""schedule durable subscription expiry reminders

Revision ID: billing_0011
Revises: billing_0010
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "billing_0011"
down_revision: str | None = "billing_0010"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    inspector = sa.inspect(op.get_bind())
    columns = {item["name"] for item in inspector.get_columns("notifications")}
    if "subscription_id" not in columns:
        op.add_column(
            "notifications",
            sa.Column("subscription_id", sa.BigInteger(), nullable=True),
        )
    if "available_at" not in columns:
        op.add_column(
            "notifications",
            sa.Column(
                "available_at",
                sa.DateTime(timezone=True),
                nullable=False,
                server_default=sa.func.now(),
            ),
        )

    foreign_keys = {
        item["name"] for item in inspector.get_foreign_keys("notifications")
    }
    if "fk_notifications_subscription_id" not in foreign_keys:
        op.create_foreign_key(
            "fk_notifications_subscription_id",
            "notifications",
            "subscriptions",
            ["subscription_id"],
            ["id"],
            ondelete="SET NULL",
        )
    unique_constraints = {
        item["name"] for item in inspector.get_unique_constraints("notifications")
    }
    if "uq_notifications_subscription_kind" not in unique_constraints:
        op.create_unique_constraint(
            "uq_notifications_subscription_kind",
            "notifications",
            ["subscription_id", "kind"],
        )
    indexes = {item["name"] for item in inspector.get_indexes("notifications")}
    if "ix_notifications_delivery" not in indexes:
        op.create_index(
            "ix_notifications_delivery",
            "notifications",
            ["status", "available_at"],
        )


def downgrade() -> None:
    op.drop_index("ix_notifications_delivery", table_name="notifications")
    op.drop_constraint(
        "uq_notifications_subscription_kind", "notifications", type_="unique"
    )
    op.drop_constraint(
        "fk_notifications_subscription_id", "notifications", type_="foreignkey"
    )
    op.drop_column("notifications", "available_at")
    op.drop_column("notifications", "subscription_id")

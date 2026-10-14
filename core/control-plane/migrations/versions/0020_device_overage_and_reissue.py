"""Track device overage and paid subscription replacement.

Revision ID: 0020
Revises: 0019
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0020"
down_revision: str | None = "0019"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "subscriptions",
        sa.Column("device_limit_exceeded_at", sa.DateTime(timezone=True)),
    )
    op.add_column(
        "subscriptions",
        sa.Column("replacement_subscription_id", sa.BigInteger()),
    )
    op.add_column(
        "subscriptions",
        sa.Column("replacement_retire_at", sa.DateTime(timezone=True)),
    )
    op.create_foreign_key(
        "fk_subscriptions_replacement",
        "subscriptions",
        "subscriptions",
        ["replacement_subscription_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_unique_constraint(
        "uq_subscriptions_replacement",
        "subscriptions",
        ["replacement_subscription_id"],
    )
    op.create_index(
        "ix_subscriptions_replacement_retire",
        "subscriptions",
        ["replacement_retire_at"],
    )


def downgrade() -> None:
    op.drop_index("ix_subscriptions_replacement_retire", table_name="subscriptions")
    op.drop_constraint("uq_subscriptions_replacement", "subscriptions", type_="unique")
    op.drop_constraint(
        "fk_subscriptions_replacement", "subscriptions", type_="foreignkey"
    )
    op.drop_column("subscriptions", "replacement_retire_at")
    op.drop_column("subscriptions", "replacement_subscription_id")
    op.drop_column("subscriptions", "device_limit_exceeded_at")

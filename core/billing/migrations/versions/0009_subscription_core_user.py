"""link every new billing subscription to its Core user

Revision ID: billing_0009
Revises: billing_0008
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "billing_0009"
down_revision: str | None = "billing_0008"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    columns = {
        item["name"] for item in sa.inspect(op.get_bind()).get_columns("subscriptions")
    }
    if "core_user_id" not in columns:
        op.add_column("subscriptions", sa.Column("core_user_id", sa.BigInteger()))
        op.create_unique_constraint(
            "uq_subscriptions_core_user_id", "subscriptions", ["core_user_id"]
        )


def downgrade() -> None:
    columns = {
        item["name"] for item in sa.inspect(op.get_bind()).get_columns("subscriptions")
    }
    if "core_user_id" in columns:
        op.drop_constraint(
            "uq_subscriptions_core_user_id", "subscriptions", type_="unique"
        )
        op.drop_column("subscriptions", "core_user_id")

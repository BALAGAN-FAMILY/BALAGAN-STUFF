"""rename Core identity link and allow historical shared subscriptions

Revision ID: billing_0010
Revises: billing_0009
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "billing_0010"
down_revision: str | None = "billing_0009"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    columns = {
        item["name"] for item in sa.inspect(op.get_bind()).get_columns("subscriptions")
    }
    if "core_user_id" not in columns:
        return
    op.drop_constraint("uq_subscriptions_core_user_id", "subscriptions", type_="unique")
    if "core_subscription_id" in columns:
        op.drop_column("subscriptions", "core_user_id")
    else:
        op.alter_column(
            "subscriptions",
            "core_user_id",
            new_column_name="core_subscription_id",
        )


def downgrade() -> None:
    raise RuntimeError("billing_0010 requires restoring the database backup")

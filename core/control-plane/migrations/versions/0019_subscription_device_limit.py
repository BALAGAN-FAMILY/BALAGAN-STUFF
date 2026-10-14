"""Store the purchased HWID limit on each subscription.

Revision ID: 0019
Revises: 0018
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0019"
down_revision: str | None = "0018"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "subscriptions",
        sa.Column(
            "device_limit", sa.Integer(), nullable=False, server_default="3"
        ),
    )
    op.execute("UPDATE subscriptions SET device_limit = 5 WHERE kind = 'regular'")
    op.create_check_constraint(
        "ck_subscriptions_device_limit",
        "subscriptions",
        "device_limit BETWEEN 1 AND 10",
    )


def downgrade() -> None:
    op.drop_constraint(
        "ck_subscriptions_device_limit", "subscriptions", type_="check"
    )
    op.drop_column("subscriptions", "device_limit")

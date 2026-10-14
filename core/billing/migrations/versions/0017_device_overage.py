"""Persist deduplicated device-overage alerts.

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


def downgrade() -> None:
    op.drop_constraint("uq_notifications_dedup_key", "notifications", type_="unique")
    op.drop_column("notifications", "dedup_key")

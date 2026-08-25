"""add commercial access tiers

Revision ID: billing_0004
Revises: billing_0003
Create Date: 2026-08-25
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "billing_0004"
down_revision: str | None = "billing_0003"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    for table in ("plans", "customers", "orders"):
        columns = {item["name"] for item in inspector.get_columns(table)}
        if "access_tier" not in columns:
            op.add_column(
                table,
                sa.Column(
                    "access_tier",
                    sa.String(length=16),
                    nullable=False,
                    server_default="regions",
                ),
            )


def downgrade() -> None:
    for table in ("orders", "customers", "plans"):
        op.drop_column(table, "access_tier")

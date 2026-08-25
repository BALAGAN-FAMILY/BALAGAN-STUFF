"""add user access tier

Revision ID: 0004
Revises: 0003
Create Date: 2026-08-25
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0004"
down_revision: str | None = "0003"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    columns = {item["name"] for item in sa.inspect(op.get_bind()).get_columns("users")}
    if "access_tier" not in columns:
        op.add_column(
            "users",
            sa.Column(
                "access_tier",
                sa.String(length=16),
                nullable=False,
                server_default="regions",
            ),
        )


def downgrade() -> None:
    op.drop_column("users", "access_tier")

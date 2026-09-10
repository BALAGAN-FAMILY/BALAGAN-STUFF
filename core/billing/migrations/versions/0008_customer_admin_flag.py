"""store Telegram administrator authority on customers

Revision ID: billing_0008
Revises: billing_0007
Create Date: 2026-09-10
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "billing_0008"
down_revision: str | None = "billing_0007"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    columns = {
        item["name"]
        for item in sa.inspect(op.get_bind()).get_columns("customers")
    }
    if "is_admin" in columns:
        return
    op.add_column(
        "customers",
        sa.Column(
            "is_admin",
            sa.Boolean(),
            nullable=False,
            server_default=sa.false(),
        ),
    )


def downgrade() -> None:
    columns = {
        item["name"]
        for item in sa.inspect(op.get_bind()).get_columns("customers")
    }
    if "is_admin" in columns:
        op.drop_column("customers", "is_admin")

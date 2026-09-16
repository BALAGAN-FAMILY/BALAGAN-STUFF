"""store inbound publication status as a boolean

Revision ID: 0010
Revises: 0009
Create Date: 2026-09-15
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0010"
down_revision: str | None = "0009"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.drop_constraint(
        "ck_inbound_instances_status",
        "inbound_instances",
        type_="check",
    )
    op.alter_column(
        "inbound_instances",
        "status",
        existing_type=sa.String(length=16),
        existing_nullable=False,
        server_default=None,
    )
    op.alter_column(
        "inbound_instances",
        "status",
        existing_type=sa.String(length=16),
        type_=sa.Boolean(),
        existing_nullable=False,
        postgresql_using="status = 'active'",
    )
    op.alter_column(
        "inbound_instances",
        "status",
        existing_type=sa.Boolean(),
        existing_nullable=False,
        server_default=sa.true(),
    )


def downgrade() -> None:
    op.alter_column(
        "inbound_instances",
        "status",
        existing_type=sa.Boolean(),
        existing_nullable=False,
        server_default=None,
    )
    op.alter_column(
        "inbound_instances",
        "status",
        existing_type=sa.Boolean(),
        type_=sa.String(length=16),
        existing_nullable=False,
        postgresql_using="CASE WHEN status THEN 'active' ELSE 'disabled' END",
    )
    op.alter_column(
        "inbound_instances",
        "status",
        existing_type=sa.String(length=16),
        existing_nullable=False,
        server_default="active",
    )
    op.create_check_constraint(
        "ck_inbound_instances_status",
        "inbound_instances",
        "status IN ('active', 'disabled')",
    )

"""add operator-managed inbound names and publication status

Revision ID: 0009
Revises: 0008
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0009"
down_revision: str | None = "0008"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.alter_column(
        "inbound_instances",
        "status",
        new_column_name="runtime_status",
    )
    op.add_column(
        "inbound_instances",
        sa.Column(
            "name",
            sa.String(length=256),
            nullable=False,
            server_default="",
        ),
    )
    op.add_column(
        "inbound_instances",
        sa.Column(
            "status",
            sa.String(length=16),
            nullable=False,
            server_default="active",
        ),
    )
    op.create_check_constraint(
        "ck_inbound_instances_status",
        "inbound_instances",
        "status IN ('active', 'disabled')",
    )


def downgrade() -> None:
    op.drop_constraint(
        "ck_inbound_instances_status",
        "inbound_instances",
        type_="check",
    )
    op.drop_column("inbound_instances", "status")
    op.drop_column("inbound_instances", "name")
    op.alter_column(
        "inbound_instances",
        "runtime_status",
        new_column_name="status",
    )

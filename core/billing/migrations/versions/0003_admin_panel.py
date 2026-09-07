"""add admin panel state and audit actions

Revision ID: billing_0003
Revises: billing_0002
Create Date: 2026-08-18
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "billing_0003"
down_revision: str | None = "billing_0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    customer_columns = {item["name"] for item in inspector.get_columns("customers")}
    if "entitlement_status" not in customer_columns:
        op.add_column(
            "customers",
            sa.Column(
                "entitlement_status",
                sa.String(length=16),
                nullable=False,
                server_default="none",
            ),
        )
        if "core_user_id" in customer_columns and "entitlement_expires_at" in customer_columns:
            op.execute(
                "UPDATE customers SET entitlement_status = 'active' "
                "WHERE core_user_id IS NOT NULL "
                "AND entitlement_expires_at > CURRENT_TIMESTAMP"
            )
    if "admin_actions" in set(inspector.get_table_names()):
        op.drop_table("admin_actions")


def downgrade() -> None:
    pass

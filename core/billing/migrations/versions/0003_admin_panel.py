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
        op.execute(
            "UPDATE customers SET entitlement_status = 'active' "
            "WHERE core_user_id IS NOT NULL "
            "AND entitlement_expires_at > CURRENT_TIMESTAMP"
        )
    if "admin_actions" not in set(inspector.get_table_names()):
        op.create_table(
            "admin_actions",
            sa.Column("id", sa.String(length=36), nullable=False),
            sa.Column("actor_telegram_id", sa.BigInteger(), nullable=False),
            sa.Column("target_telegram_id", sa.BigInteger(), nullable=False),
            sa.Column("action", sa.String(length=32), nullable=False),
            sa.Column("reference_id", sa.String(length=36), nullable=True),
            sa.Column("details", sa.Text(), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
            sa.PrimaryKeyConstraint("id"),
        )


def downgrade() -> None:
    op.drop_table("admin_actions")
    op.drop_column("customers", "entitlement_status")

"""add affiliate partners and immutable customer attribution

Revision ID: billing_0005
Revises: billing_0004
Create Date: 2026-08-30
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "billing_0005"
down_revision: str | None = "billing_0004"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    if "partners" in set(sa.inspect(op.get_bind()).get_table_names()):
        return
    op.create_table(
        "partners",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("telegram_id", sa.BigInteger(), nullable=True, unique=True),
        sa.Column("name", sa.String(128), nullable=False),
        sa.Column("ref_code", sa.String(64), nullable=False, unique=True),
        sa.Column("promo_code", sa.String(64), nullable=True, unique=True),
        sa.Column("commission_basis_points", sa.Integer(), nullable=False),
        sa.Column(
            "commission_model",
            sa.String(24),
            nullable=False,
            server_default="recurring_percent",
        ),
        sa.Column("fixed_amount_kopecks", sa.Integer(), nullable=True),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "commission_basis_points >= 0 AND commission_basis_points <= 10000",
            name="ck_partner_commission_range",
        ),
    )
    op.add_column("customers", sa.Column("partner_id", sa.String(36), nullable=True))
    op.add_column(
        "customers", sa.Column("first_started_at", sa.DateTime(timezone=True))
    )
    op.add_column("customers", sa.Column("referred_at", sa.DateTime(timezone=True)))
    op.create_foreign_key(
        "fk_customers_partner",
        "customers",
        "partners",
        ["partner_id"],
        ["id"],
        ondelete="RESTRICT",
    )
    # Existing customers have already started the bot and cannot be attributed later.
    op.execute("UPDATE customers SET first_started_at = created_at")
    op.create_table(
        "partner_transactions",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column(
            "partner_id",
            sa.String(36),
            sa.ForeignKey("partners.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column(
            "customer_id",
            sa.String(36),
            sa.ForeignKey("customers.id", ondelete="RESTRICT"),
        ),
        sa.Column(
            "order_id",
            sa.String(36),
            sa.ForeignKey("orders.id", ondelete="RESTRICT"),
        ),
        sa.Column("external_reference", sa.String(128)),
        sa.Column("amount_kopecks", sa.Integer(), nullable=False),
        sa.Column("source_amount_kopecks", sa.Integer()),
        sa.Column("type", sa.String(16), nullable=False),
        sa.Column("comment", sa.Text()),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint(
            "external_reference", "type", name="uq_partner_tx_external_type"
        ),
        sa.CheckConstraint(
            "type IN ('reward', 'payout', 'refund')", name="ck_partner_tx_type"
        ),
        sa.CheckConstraint("amount_kopecks <> 0", name="ck_partner_tx_nonzero"),
    )
    op.create_index("ix_customers_partner_id", "customers", ["partner_id"])
    op.create_index(
        "uq_partner_reward_order",
        "partner_transactions",
        ["order_id"],
        unique=True,
        postgresql_where=sa.text("type = 'reward'"),
        sqlite_where=sa.text("type = 'reward'"),
    )
    op.create_index(
        "ix_partner_transactions_partner_created",
        "partner_transactions",
        ["partner_id", "created_at"],
    )


def downgrade() -> None:
    op.drop_index("uq_partner_reward_order")
    op.drop_index("ix_partner_transactions_partner_created")
    op.drop_index("ix_customers_partner_id")
    op.drop_table("partner_transactions")
    op.drop_constraint("fk_customers_partner", "customers", type_="foreignkey")
    op.drop_column("customers", "referred_at")
    op.drop_column("customers", "first_started_at")
    op.drop_column("customers", "partner_id")
    op.drop_table("partners")

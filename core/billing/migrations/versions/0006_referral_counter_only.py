"""simplify affiliates to referral counters

Revision ID: billing_0006
Revises: billing_0005
Create Date: 2026-08-30
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "billing_0006"
down_revision: str | None = "billing_0005"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        """
        DO $$
        BEGIN
            IF to_regclass('public.partner_transactions') IS NOT NULL THEN
                IF EXISTS (SELECT 1 FROM partner_transactions) THEN
                    RAISE EXCEPTION
                        'billing_0006 refuses to discard partner transactions';
                END IF;
            END IF;
        END
        $$
        """
    )
    tables = set(sa.inspect(op.get_bind()).get_table_names())
    if "partner_transactions" in tables:
        op.drop_table("partner_transactions")
    columns = {item["name"] for item in sa.inspect(op.get_bind()).get_columns("partners")}
    if "commission_basis_points" in columns:
        op.drop_constraint("ck_partner_commission_range", "partners", type_="check")
        op.drop_column("partners", "fixed_amount_kopecks")
        op.drop_column("partners", "commission_model")
        op.drop_column("partners", "commission_basis_points")


def downgrade() -> None:
    op.add_column(
        "partners",
        sa.Column(
            "commission_basis_points",
            sa.Integer(),
            nullable=False,
            server_default="0",
        ),
    )
    op.add_column(
        "partners",
        sa.Column(
            "commission_model",
            sa.String(24),
            nullable=False,
            server_default="recurring_percent",
        ),
    )
    op.add_column(
        "partners", sa.Column("fixed_amount_kopecks", sa.Integer(), nullable=True)
    )
    op.create_check_constraint(
        "ck_partner_commission_range",
        "partners",
        "commission_basis_points >= 0 AND commission_basis_points <= 10000",
    )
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
    op.create_index(
        "uq_partner_reward_order",
        "partner_transactions",
        ["order_id"],
        unique=True,
        postgresql_where=sa.text("type = 'reward'"),
    )
    op.create_index(
        "ix_partner_transactions_partner_created",
        "partner_transactions",
        ["partner_id", "created_at"],
    )

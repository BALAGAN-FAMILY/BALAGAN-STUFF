"""add independently managed discount promo codes

Revision ID: billing_0012
Revises: billing_0011
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "billing_0012"
down_revision: str | None = "billing_0011"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "discount_promos",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("code", sa.String(length=32), nullable=False),
        sa.Column("discount_percent", sa.Integer(), nullable=False),
        sa.Column("duration_hours", sa.Integer(), nullable=False),
        sa.Column("valid_until", sa.DateTime(timezone=True), nullable=False),
        sa.Column("max_redemptions", sa.Integer(), nullable=False),
        sa.Column(
            "redemption_count",
            sa.Integer(),
            nullable=False,
            server_default="0",
        ),
        sa.Column(
            "is_active", sa.Boolean(), nullable=False, server_default=sa.true()
        ),
        sa.Column("created_by_telegram_id", sa.BigInteger(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("code"),
    )
    op.add_column(
        "customers",
        sa.Column("selected_discount_promo_id", sa.BigInteger(), nullable=True),
    )
    op.create_foreign_key(
        "fk_customers_selected_discount_promo_id",
        "customers",
        "discount_promos",
        ["selected_discount_promo_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.add_column(
        "orders", sa.Column("base_amount_rubles", sa.Integer(), nullable=True)
    )
    op.execute("UPDATE orders SET base_amount_rubles = amount_rubles")
    op.alter_column("orders", "base_amount_rubles", nullable=False)
    op.add_column(
        "orders",
        sa.Column(
            "discount_amount_rubles",
            sa.Integer(),
            nullable=False,
            server_default="0",
        ),
    )
    op.add_column(
        "orders", sa.Column("discount_promo_id", sa.BigInteger(), nullable=True)
    )
    op.create_foreign_key(
        "fk_orders_discount_promo_id",
        "orders",
        "discount_promos",
        ["discount_promo_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_table(
        "promo_redemptions",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("promo_id", sa.BigInteger(), nullable=False),
        sa.Column("customer_id", sa.BigInteger(), nullable=False),
        sa.Column("order_id", sa.BigInteger(), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.ForeignKeyConstraint(
            ["customer_id"], ["customers.id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["order_id"], ["orders.id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["promo_id"], ["discount_promos.id"], ondelete="RESTRICT"
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("order_id"),
    )
    op.create_index(
        "ix_promo_redemptions_customer",
        "promo_redemptions",
        ["promo_id", "customer_id", "status"],
    )


def downgrade() -> None:
    op.drop_index("ix_promo_redemptions_customer", table_name="promo_redemptions")
    op.drop_table("promo_redemptions")
    op.drop_constraint("fk_orders_discount_promo_id", "orders", type_="foreignkey")
    op.drop_column("orders", "discount_promo_id")
    op.drop_column("orders", "discount_amount_rubles")
    op.drop_column("orders", "base_amount_rubles")
    op.drop_constraint(
        "fk_customers_selected_discount_promo_id", "customers", type_="foreignkey"
    )
    op.drop_column("customers", "selected_discount_promo_id")
    op.drop_table("discount_promos")

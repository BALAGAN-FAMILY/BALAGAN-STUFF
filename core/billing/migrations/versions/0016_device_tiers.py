"""Keep legacy renewal prices and snapshot purchased device limits.

Revision ID: billing_0016
Revises: billing_0015
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "billing_0016"
down_revision: str | None = "billing_0015"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "plans",
        sa.Column("device_limit", sa.Integer(), nullable=False, server_default="5"),
    )
    op.add_column(
        "plans",
        sa.Column(
            "renewal_only", sa.Boolean(), nullable=False, server_default=sa.false()
        ),
    )
    op.add_column(
        "orders",
        sa.Column("device_limit", sa.Integer(), nullable=False, server_default="5"),
    )
    op.add_column(
        "subscriptions",
        sa.Column("device_limit", sa.Integer(), nullable=False, server_default="5"),
    )
    op.add_column(
        "subscriptions",
        sa.Column(
            "legacy_pricing", sa.Boolean(), nullable=False, server_default=sa.false()
        ),
    )
    op.execute("UPDATE subscriptions SET legacy_pricing = true")
    op.execute(
        "UPDATE plans SET renewal_only = true "
        "WHERE code IN ('std_m1', 'std_m3', 'std_m6', "
        "'reg_m1', 'reg_m3', 'reg_m6', 'std_m12', 'reg_m12', "
        "'m1', 'm3', 'm12')"
    )
    for table in ("plans", "orders", "subscriptions"):
        op.create_check_constraint(
            f"ck_{table}_device_limit", table, "device_limit BETWEEN 1 AND 10"
        )


def downgrade() -> None:
    for table in ("subscriptions", "orders", "plans"):
        op.drop_constraint(f"ck_{table}_device_limit", table, type_="check")
    op.drop_column("subscriptions", "legacy_pricing")
    op.drop_column("subscriptions", "device_limit")
    op.drop_column("orders", "device_limit")
    op.drop_column("plans", "renewal_only")
    op.drop_column("plans", "device_limit")

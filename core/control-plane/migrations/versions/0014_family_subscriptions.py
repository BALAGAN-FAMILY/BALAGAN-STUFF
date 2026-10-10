"""Add family subscription identity and policy.

Revision ID: 0014
Revises: 0013
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0014"
down_revision: str | None = "0013"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "subscriptions",
        sa.Column("kind", sa.String(16), nullable=False, server_default="regular"),
    )
    op.add_column(
        "subscriptions", sa.Column("family_label", sa.String(80), nullable=True)
    )
    op.create_check_constraint(
        "ck_subscriptions_family_policy",
        "subscriptions",
        "(kind = 'regular' AND family_label IS NULL) OR "
        "(kind = 'family' AND family_label IS NOT NULL "
        "AND expires_at IS NULL AND access_tier = 'regions')",
    )
    op.create_index("ix_subscriptions_family_kind", "subscriptions", ["kind", "id"])
    op.create_index(
        "uq_subscriptions_active_family_label",
        "subscriptions",
        ["family_label"],
        unique=True,
        postgresql_where=sa.text("kind = 'family' AND status = 'active'"),
    )


def downgrade() -> None:
    op.drop_index("uq_subscriptions_active_family_label", table_name="subscriptions")
    op.drop_index("ix_subscriptions_family_kind", table_name="subscriptions")
    op.drop_constraint("ck_subscriptions_family_policy", "subscriptions", type_="check")
    op.drop_column("subscriptions", "family_label")
    op.drop_column("subscriptions", "kind")

"""Scope family subscriptions to the creating Telegram administrator.

Revision ID: 0015
Revises: 0014
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import context, op

revision: str = "0015"
down_revision: str | None = "0014"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    raw_owner = context.get_x_argument(as_dictionary=True).get(
        "family_legacy_owner_telegram_id"
    )
    owner = None
    if raw_owner is not None:
        try:
            owner = int(raw_owner)
        except ValueError as exc:
            raise RuntimeError("legacy family owner must be a positive BIGINT") from exc
        if not 0 < owner <= 2**63 - 1:
            raise RuntimeError("legacy family owner must be a positive BIGINT")
    if owner is None:
        if context.is_offline_mode():
            raise RuntimeError(
                "offline migration requires family_legacy_owner_telegram_id"
            )
        has_family = op.get_bind().scalar(
            sa.text("SELECT EXISTS (SELECT 1 FROM subscriptions WHERE kind = 'family')")
        )
        if has_family:
            raise RuntimeError(
                "existing family subscriptions require family_legacy_owner_telegram_id"
            )

    op.add_column(
        "subscriptions",
        sa.Column("family_owner_telegram_id", sa.BigInteger(), nullable=True),
    )
    if owner is not None:
        subscriptions = sa.table(
            "subscriptions",
            sa.column("kind", sa.String()),
            sa.column("family_owner_telegram_id", sa.BigInteger()),
        )
        op.execute(
            subscriptions.update()
            .where(subscriptions.c.kind == "family")
            .values(family_owner_telegram_id=owner)
        )
    op.create_check_constraint(
        "ck_subscriptions_family_owner",
        "subscriptions",
        "family_owner_telegram_id IS NULL OR "
        "(kind = 'family' AND family_owner_telegram_id > 0)",
    )
    op.drop_index("uq_subscriptions_active_family_label", table_name="subscriptions")
    op.create_index(
        "uq_subscriptions_active_family_owner_label",
        "subscriptions",
        ["family_owner_telegram_id", "family_label"],
        unique=True,
        postgresql_where=sa.text("kind = 'family' AND status = 'active'"),
    )
    op.create_index(
        "ix_subscriptions_family_owner",
        "subscriptions",
        ["family_owner_telegram_id", "id"],
        postgresql_where=sa.text("kind = 'family'"),
    )


def downgrade() -> None:
    # Recreate first: conflicting labels must abort without dropping the owner data.
    op.create_index(
        "uq_subscriptions_active_family_label",
        "subscriptions",
        ["family_label"],
        unique=True,
        postgresql_where=sa.text("kind = 'family' AND status = 'active'"),
    )
    op.drop_index("ix_subscriptions_family_owner", table_name="subscriptions")
    op.drop_index(
        "uq_subscriptions_active_family_owner_label", table_name="subscriptions"
    )
    op.drop_constraint("ck_subscriptions_family_owner", "subscriptions", type_="check")
    op.drop_column("subscriptions", "family_owner_telegram_id")

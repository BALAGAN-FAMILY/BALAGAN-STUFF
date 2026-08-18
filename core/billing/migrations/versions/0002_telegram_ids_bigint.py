"""store Telegram identifiers as bigint

Revision ID: billing_0002
Revises: billing_0001
Create Date: 2026-08-18
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.types import TypeEngine

revision: str = "billing_0002"
down_revision: str | None = "billing_0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    _change_type(sa.Integer(), sa.BigInteger())


def downgrade() -> None:
    _change_type(sa.BigInteger(), sa.Integer())


def _change_type(existing_type: TypeEngine, target_type: TypeEngine) -> None:
    inspector = sa.inspect(op.get_bind())
    for table in ("customers", "notifications"):
        current = next(
            item["type"]
            for item in inspector.get_columns(table)
            if item["name"] == "telegram_id"
        )
        if isinstance(current, type(target_type)):
            continue
        with op.batch_alter_table(table) as batch:
            batch.alter_column(
                "telegram_id",
                existing_type=existing_type,
                type_=target_type,
                existing_nullable=False,
            )

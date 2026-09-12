"""allow multiple Core users for one Telegram account

Revision ID: 0007
Revises: 0006
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0007"
down_revision: str | None = "0006"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    inspector = sa.inspect(op.get_bind())
    for constraint in inspector.get_unique_constraints("users"):
        if constraint.get("column_names") == ["telegram_id"]:
            op.drop_constraint(constraint["name"], "users", type_="unique")
    indexes = {item["name"] for item in inspector.get_indexes("users")}
    if "ix_users_telegram_id" not in indexes:
        op.create_index("ix_users_telegram_id", "users", ["telegram_id"])


def downgrade() -> None:
    duplicates = op.get_bind().execute(
        sa.text(
            "SELECT telegram_id FROM users WHERE telegram_id IS NOT NULL "
            "GROUP BY telegram_id HAVING count(*) > 1 LIMIT 1"
        )
    ).first()
    if duplicates:
        raise RuntimeError("cannot restore unique telegram_id with duplicate users")
    op.drop_index("ix_users_telegram_id", table_name="users")
    op.create_unique_constraint("users_telegram_id_key", "users", ["telegram_id"])

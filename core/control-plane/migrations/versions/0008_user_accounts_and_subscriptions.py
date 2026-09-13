"""normalize Core users and subscriptions without rotating identities

Revision ID: 0008
Revises: 0007
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0008"
down_revision: str | None = "0007"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _rename_constraint(table: str, old: str, new: str) -> None:
    names = {
        item["name"]
        for kind in ("get_pk_constraint", "get_unique_constraints", "get_foreign_keys")
        for item in _constraint_items(kind, table)
        if item.get("name")
    }
    if old in names:
        op.execute(
            sa.text(f'ALTER TABLE "{table}" RENAME CONSTRAINT "{old}" TO "{new}"')
        )


def _constraint_items(kind: str, table: str) -> list[dict]:
    inspector = sa.inspect(op.get_bind())
    value = getattr(inspector, kind)(table)
    return [value] if isinstance(value, dict) else value


def _rename_index(old: str, new: str) -> None:
    indexes = {
        item["name"] for item in sa.inspect(op.get_bind()).get_indexes("subscriptions")
    }
    if old in indexes:
        op.execute(sa.text(f'ALTER INDEX "{old}" RENAME TO "{new}"'))


def upgrade() -> None:
    inspector = sa.inspect(op.get_bind())
    if "subscription_tokens" in inspector.get_table_names():
        unique_columns = {
            tuple(item.get("column_names") or ())
            for item in inspector.get_unique_constraints("users")
        }
        if ("telegram_id",) not in unique_columns:
            op.create_unique_constraint(
                "users_telegram_id_key", "users", ["telegram_id"]
            )
        return

    op.rename_table("subscriptions", "subscription_tokens")
    op.execute(
        "ALTER SEQUENCE IF EXISTS subscriptions_id_seq "
        "RENAME TO subscription_tokens_id_seq"
    )
    _rename_constraint(
        "subscription_tokens", "subscriptions_pkey", "subscription_tokens_pkey"
    )
    _rename_constraint(
        "subscription_tokens",
        "subscriptions_token_hash_key",
        "subscription_tokens_token_hash_key",
    )
    _rename_constraint(
        "subscription_tokens",
        "subscriptions_user_id_key",
        "subscription_tokens_subscription_id_key",
    )
    op.alter_column("subscription_tokens", "user_id", new_column_name="subscription_id")

    op.rename_table("users", "subscriptions")
    op.execute("ALTER SEQUENCE IF EXISTS users_id_seq RENAME TO subscriptions_id_seq")
    _rename_constraint("subscriptions", "users_pkey", "subscriptions_pkey")
    _rename_index("ix_users_active_expiry", "ix_subscriptions_active_expiry")
    _rename_index("ix_users_telegram_id", "ix_subscriptions_telegram_id")

    op.alter_column("idempotency_records", "user_id", new_column_name="subscription_id")
    op.alter_column("user_assignments", "user_id", new_column_name="subscription_id")
    op.alter_column(
        "user_assignments",
        "user_generation",
        new_column_name="subscription_generation",
    )
    op.alter_column("commands", "user_id", new_column_name="subscription_id")
    op.alter_column(
        "commands", "user_generation", new_column_name="subscription_generation"
    )
    op.alter_column("traffic_counters", "user_id", new_column_name="subscription_id")

    op.create_table(
        "users",
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column("telegram_id", sa.BigInteger()),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("telegram_id", name="users_telegram_id_key"),
    )
    op.create_index("ix_users_telegram_id", "users", ["telegram_id"])
    op.execute(
        """
        INSERT INTO users (id, telegram_id, created_at, updated_at)
        SELECT min(id), telegram_id, min(created_at), max(updated_at)
        FROM subscriptions
        WHERE telegram_id IS NOT NULL
        GROUP BY telegram_id
        """
    )
    op.execute(
        """
        INSERT INTO users (id, telegram_id, created_at, updated_at)
        SELECT id, NULL, created_at, updated_at
        FROM subscriptions
        WHERE telegram_id IS NULL
        """
    )
    op.execute(
        "SELECT setval('users_id_seq', "
        "GREATEST(COALESCE((SELECT max(id) FROM users), 1), 1), true)"
    )
    op.add_column("subscriptions", sa.Column("user_id", sa.BigInteger()))
    op.execute(
        """
        UPDATE subscriptions AS subscription
        SET user_id = account.id
        FROM users AS account
        WHERE subscription.telegram_id = account.telegram_id
           OR (subscription.telegram_id IS NULL AND subscription.id = account.id)
        """
    )
    op.alter_column("subscriptions", "user_id", nullable=False)
    op.create_foreign_key(
        "subscriptions_user_id_fkey",
        "subscriptions",
        "users",
        ["user_id"],
        ["id"],
        ondelete="CASCADE",
    )
    op.create_index("ix_subscriptions_user_id", "subscriptions", ["user_id"])
    op.drop_index("ix_subscriptions_telegram_id", table_name="subscriptions")
    op.drop_column("subscriptions", "telegram_id")

    _rename_constraint(
        "subscription_tokens",
        "subscriptions_user_id_fkey",
        "subscription_tokens_subscription_id_fkey",
    )


def downgrade() -> None:
    raise RuntimeError("0008 requires restoring the pre-migration database backup")

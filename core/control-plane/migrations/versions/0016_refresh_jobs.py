"""Persist administrator-triggered subscription refresh jobs.

Revision ID: 0016
Revises: 0015
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0016"
down_revision: str | None = "0015"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "refresh_jobs",
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column("scope", sa.String(16), nullable=False),
        sa.Column("actor_telegram_id", sa.BigInteger(), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("active_slot", sa.Boolean(), nullable=True, unique=True),
        sa.Column("target_subscription_ids", sa.JSON(), nullable=False),
        sa.Column("command_ids", sa.JSON(), nullable=False),
        sa.Column("replica_confirmed_ids", sa.JSON(), nullable=False),
        sa.Column("skipped_subscription_ids", sa.JSON(), nullable=False),
        sa.Column("replica_cursor", sa.Integer(), nullable=False),
        sa.Column("next_index", sa.Integer(), nullable=False),
        sa.Column("skipped", sa.Integer(), nullable=False),
        sa.Column("node_succeeded", sa.Integer(), nullable=False),
        sa.Column("failure_reason", sa.String(128), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("refresh_jobs")

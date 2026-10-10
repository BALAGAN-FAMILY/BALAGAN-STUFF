"""Index ready outbox commands for bounded dispatch scans.

Revision ID: 0017
Revises: 0016
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0017"
down_revision: str | None = "0016"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    if op.get_bind().dialect.name == "postgresql":
        with op.get_context().autocommit_block():
            op.create_index(
                "ix_command_outbox_ready",
                "command_outbox",
                ["status", "available_at", "command_id"],
                postgresql_concurrently=True,
            )
    else:
        op.create_index(
            "ix_command_outbox_ready",
            "command_outbox",
            ["status", "available_at", "command_id"],
        )


def downgrade() -> None:
    if op.get_bind().dialect.name == "postgresql":
        with op.get_context().autocommit_block():
            op.drop_index(
                "ix_command_outbox_ready",
                table_name="command_outbox",
                postgresql_concurrently=True,
            )
    else:
        op.drop_index("ix_command_outbox_ready", table_name="command_outbox")

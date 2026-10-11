"""use bigint identities and Telegram identity in Core

Revision ID: 0006
Revises: 0005
"""

from collections.abc import Sequence
from pathlib import Path

import sqlalchemy as sa
from alembic import op

revision: str = "0006"
down_revision: str | None = "0005"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    bind = op.get_bind()
    tables = set(sa.inspect(bind).get_table_names())
    for table in tables.intersection(
        {
            "users",
            "subscriptions",
            "idempotency_records",
            "nodes",
            "node_credentials",
            "enrollment_tokens",
            "inbound_instances",
            "user_assignments",
            "client_configs",
            "commands",
            "command_outbox",
            "node_reports",
            "traffic_counters",
            "audit_log",
        }
    ):
        if bind.execute(
            sa.select(sa.literal(1)).select_from(sa.table(table)).limit(1)
        ).first():
            raise RuntimeError(
                f"0006 requires an empty {table} table to rebuild UUID ids"
            )
    if "users" in tables:
        op.drop_table("traffic_counters") if "traffic_counters" in tables else None
        op.drop_table("client_configs")
        op.drop_table("user_assignments")
        op.drop_table("command_outbox")
        op.drop_table("commands")
        op.drop_table("node_reports")
        op.drop_table("node_credentials")
        op.drop_table("inbound_instances")
        op.drop_table("subscriptions")
        op.drop_table("idempotency_records")
        op.drop_table("enrollment_tokens")
        op.drop_table("audit_log")
        op.drop_table("nodes")
        op.drop_table("users")
    snapshot = Path(__file__).parents[1] / "snapshots" / "core_0006.sql"
    op.execute(sa.text(snapshot.read_text(encoding="utf-8")))


def downgrade() -> None:
    raise RuntimeError("0006 is intentionally irreversible")

"""Isolate temporary rotation identities from production fanout."""

import sqlalchemy as sa
from alembic import op

revision = "0019"
down_revision = "0018"
branch_labels = None
depends_on = None


def upgrade():
    for table in ("nodes", "enrollment_tokens"):
        op.add_column(table, sa.Column("rotation_id", sa.Uuid(), nullable=True))
        op.create_index(f"ix_{table}_rotation_id", table, ["rotation_id"], unique=True)


def downgrade():
    for table in ("enrollment_tokens", "nodes"):
        op.drop_index(f"ix_{table}_rotation_id", table_name=table)
        op.drop_column(table, "rotation_id")

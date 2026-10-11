"""initial autonomous billing schema

Revision ID: billing_0001
Revises:
Create Date: 2026-08-18
"""

from collections.abc import Sequence
from pathlib import Path

import sqlalchemy as sa
from alembic import op

revision: str = "billing_0001"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    snapshot = Path(__file__).parents[1] / "snapshots" / "billing_0001.sql"
    op.execute(sa.text(snapshot.read_text(encoding="utf-8")))


def downgrade() -> None:
    snapshot = Path(__file__).parents[1] / "snapshots" / "billing_0001_down.sql"
    op.execute(sa.text(snapshot.read_text(encoding="utf-8")))

"""initial autonomous billing schema

Revision ID: billing_0001
Revises:
Create Date: 2026-08-18
"""

from collections.abc import Sequence

from alembic import op

from billing import models  # noqa: F401
from billing.database import Base

revision: str = "billing_0001"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    Base.metadata.create_all(bind=op.get_bind())


def downgrade() -> None:
    Base.metadata.drop_all(bind=op.get_bind())

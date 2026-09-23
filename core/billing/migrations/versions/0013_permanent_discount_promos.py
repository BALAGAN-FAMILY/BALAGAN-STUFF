"""allow permanent discount promo codes

Revision ID: billing_0013
Revises: billing_0012
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "billing_0013"
down_revision: str | None = "billing_0012"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.alter_column(
        "discount_promos",
        "valid_until",
        existing_type=sa.DateTime(timezone=True),
        nullable=True,
    )


def downgrade() -> None:
    op.execute(
        "UPDATE discount_promos SET valid_until = CURRENT_TIMESTAMP "
        "WHERE valid_until IS NULL"
    )
    op.alter_column(
        "discount_promos",
        "valid_until",
        existing_type=sa.DateTime(timezone=True),
        nullable=False,
    )

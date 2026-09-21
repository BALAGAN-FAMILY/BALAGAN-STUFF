"""add six-month plans and explicit subscription renewals

Revision ID: billing_0014
Revises: billing_0013
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "billing_0014"
down_revision: str | None = "billing_0013"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "orders",
        sa.Column(
            "operation",
            sa.String(length=16),
            nullable=False,
            server_default="issue",
        ),
    )
    op.execute("UPDATE plans SET price_rubles = 540 WHERE code = 'std_m3'")
    op.execute("UPDATE plans SET price_rubles = 810 WHERE code = 'reg_m3'")
    op.execute(
        """
        INSERT INTO plans
            (code, display_name, access_tier, duration_days,
             price_rubles, sort_order, active)
        VALUES
            ('std_m6', 'Обычный · 6 месяцев', 'standard', 180, 960, 3, true),
            ('reg_m6', 'Регионы · 6 месяцев', 'regions', 180, 1440, 6, true)
        ON CONFLICT (code) DO UPDATE SET
            display_name = EXCLUDED.display_name,
            access_tier = EXCLUDED.access_tier,
            duration_days = EXCLUDED.duration_days,
            price_rubles = EXCLUDED.price_rubles,
            sort_order = EXCLUDED.sort_order,
            active = true
        """
    )
    op.execute("UPDATE plans SET active = false WHERE code IN ('std_m12', 'reg_m12')")


def downgrade() -> None:
    op.execute("UPDATE plans SET active = false WHERE code IN ('std_m6', 'reg_m6')")
    op.execute("UPDATE plans SET price_rubles = 510 WHERE code = 'std_m3'")
    op.execute("UPDATE plans SET price_rubles = 765 WHERE code = 'reg_m3'")
    op.execute("UPDATE plans SET active = true WHERE code IN ('std_m12', 'reg_m12')")
    op.drop_column("orders", "operation")

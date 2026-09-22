"""publish subscription links through the CDN hostname

Revision ID: billing_0015
Revises: billing_0014
"""

from collections.abc import Sequence

from alembic import op


revision: str = "billing_0015"
down_revision: str | None = "billing_0014"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        """
        UPDATE subscriptions
        SET subscription_url =
                'https://core-cdn.balaganet.site/subscriptions/' ||
                substr(
                    subscription_url,
                    length('https://core.balaganet.site/subscriptions/') + 1
                ),
            updated_at = now()
        WHERE subscription_url LIKE
              'https://core.balaganet.site/subscriptions/%'
        """
    )


def downgrade() -> None:
    op.execute(
        """
        UPDATE subscriptions
        SET subscription_url =
                'https://core.balaganet.site/subscriptions/' ||
                substr(
                    subscription_url,
                    length('https://core-cdn.balaganet.site/subscriptions/') + 1
                ),
            updated_at = now()
        WHERE subscription_url LIKE
              'https://core-cdn.balaganet.site/subscriptions/%'
        """
    )

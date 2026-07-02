import uuid
from datetime import datetime, timezone

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Subscription
from app.db.repositories.base import BaseRepository
from app.domain.enums import SubscriptionStatus


class SubscriptionRepository(BaseRepository[Subscription]):
    def __init__(self, session: AsyncSession) -> None:
        super().__init__(session, Subscription)

    async def get_active_for_user(self, user_id: uuid.UUID) -> Subscription | None:
        result = await self._session.execute(
            select(Subscription)
            .where(Subscription.user_id == user_id)
            .where(Subscription.status == SubscriptionStatus.ACTIVE)
        )
        return result.scalar_one_or_none()

    async def count_active(self) -> int:
        result = await self._session.execute(
            select(func.count()).select_from(Subscription).where(
                Subscription.status == SubscriptionStatus.ACTIVE
            )
        )
        return result.scalar_one()

    async def list_expired_due(self) -> list[Subscription]:
        """Активные подписки, у которых истёк срок."""
        now = datetime.now(tz=timezone.utc)
        result = await self._session.execute(
            select(Subscription)
            .where(Subscription.status == SubscriptionStatus.ACTIVE)
            .where(Subscription.expires_at.is_not(None))
            .where(Subscription.expires_at < now)
        )
        return list(result.scalars().all())

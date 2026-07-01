import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import SubscriptionToken
from app.db.repositories.base import BaseRepository


class SubscriptionTokenRepository(BaseRepository[SubscriptionToken]):
    def __init__(self, session: AsyncSession) -> None:
        super().__init__(session, SubscriptionToken)

    async def get_active_for_user(self, user_id: uuid.UUID) -> SubscriptionToken | None:
        result = await self._session.execute(
            select(SubscriptionToken)
            .where(SubscriptionToken.user_id == user_id)
            .where(SubscriptionToken.is_active.is_(True))
        )
        return result.scalar_one_or_none()

    async def get_by_token_value(self, token: str) -> SubscriptionToken | None:
        result = await self._session.execute(
            select(SubscriptionToken)
            .where(SubscriptionToken.token == token)
            .where(SubscriptionToken.is_active.is_(True))
        )
        return result.scalar_one_or_none()

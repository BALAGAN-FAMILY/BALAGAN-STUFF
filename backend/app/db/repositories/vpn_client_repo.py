import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Subscription, VpnClient
from app.db.repositories.base import BaseRepository
from app.domain.enums import SubscriptionStatus


class VpnClientRepository(BaseRepository[VpnClient]):
    def __init__(self, session: AsyncSession) -> None:
        super().__init__(session, VpnClient)

    async def get_for_user_node(
        self, user_id: uuid.UUID, node_id: uuid.UUID
    ) -> VpnClient | None:
        result = await self._session.execute(
            select(VpnClient)
            .where(VpnClient.user_id == user_id)
            .where(VpnClient.node_id == node_id)
        )
        return result.scalar_one_or_none()

    async def list_for_user(self, user_id: uuid.UUID) -> list[VpnClient]:
        result = await self._session.execute(
            select(VpnClient).where(VpnClient.user_id == user_id)
        )
        return list(result.scalars().all())

    async def list_active_for_node(self, node_id: uuid.UUID) -> list[VpnClient]:
        """Клиенты на ноде, у которых есть активная подписка.
        Используется Provisioner для сверки ожидаемого состояния.
        """
        result = await self._session.execute(
            select(VpnClient)
            .join(
                Subscription,
                (Subscription.user_id == VpnClient.user_id)
                & (Subscription.status == SubscriptionStatus.ACTIVE),
            )
            .where(VpnClient.node_id == node_id)
        )
        return list(result.scalars().all())

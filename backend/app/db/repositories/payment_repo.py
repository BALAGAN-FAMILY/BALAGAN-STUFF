import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Payment
from app.db.repositories.base import BaseRepository
from app.domain.enums import PaymentStatus


class PaymentRepository(BaseRepository[Payment]):
    def __init__(self, session: AsyncSession) -> None:
        super().__init__(session, Payment)

    async def get_by_inv_id(self, inv_id: int) -> Payment | None:
        result = await self._session.execute(
            select(Payment).where(Payment.inv_id == inv_id)
        )
        return result.scalar_one_or_none()

    async def get_by_idempotency_key(self, key: str) -> Payment | None:
        result = await self._session.execute(
            select(Payment).where(Payment.idempotency_key == key)
        )
        return result.scalar_one_or_none()

    async def get_pending_for_user_plan(
        self, user_id: uuid.UUID, plan_id: uuid.UUID
    ) -> Payment | None:
        result = await self._session.execute(
            select(Payment)
            .where(Payment.user_id == user_id)
            .where(Payment.plan_id == plan_id)
            .where(Payment.status == PaymentStatus.PENDING)
            .order_by(Payment.created_at.desc())
            .limit(1)
        )
        return result.scalar_one_or_none()

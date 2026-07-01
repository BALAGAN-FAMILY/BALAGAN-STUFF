from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Plan
from app.db.repositories.base import BaseRepository


class PlanRepository(BaseRepository[Plan]):
    def __init__(self, session: AsyncSession) -> None:
        super().__init__(session, Plan)

    async def get_by_code(self, code: str) -> Plan | None:
        result = await self._session.execute(
            select(Plan).where(Plan.code == code)
        )
        return result.scalar_one_or_none()

    async def list_active(self) -> list[Plan]:
        result = await self._session.execute(
            select(Plan).where(Plan.is_active.is_(True)).order_by(Plan.sort_order)
        )
        return list(result.scalars().all())

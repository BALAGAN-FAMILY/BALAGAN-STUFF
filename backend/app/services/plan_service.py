from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Plan
from app.db.repositories.plan_repo import PlanRepository
from app.domain.exceptions import PlanNotFoundError


class PlanService:
    def __init__(self, session: AsyncSession) -> None:
        self._plan_repo = PlanRepository(session)

    async def list_active(self) -> list[Plan]:
        return await self._plan_repo.list_active()

    async def get_by_code(self, code: str) -> Plan:
        plan = await self._plan_repo.get_by_code(code)
        if plan is None or not plan.is_active:
            raise PlanNotFoundError(f"active plan code={code!r} not found")
        return plan

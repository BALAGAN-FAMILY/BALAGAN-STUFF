import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Plan
from app.db.repositories.plan_repo import PlanRepository


async def test_list_active_returns_seed_plans(db_session: AsyncSession) -> None:
    repo = PlanRepository(db_session)
    plans = await repo.list_active()
    codes = {p.code for p in plans}
    assert {"m1", "m3", "m12"} == codes


async def test_list_active_ordered_by_sort_order(db_session: AsyncSession) -> None:
    repo = PlanRepository(db_session)
    plans = await repo.list_active()
    orders = [p.sort_order for p in plans]
    assert orders == sorted(orders)


async def test_get_by_code_found(db_session: AsyncSession) -> None:
    repo = PlanRepository(db_session)
    plan = await repo.get_by_code("m1")
    assert plan is not None
    assert plan.duration_days == 30
    assert plan.price_kopecks == 20000


async def test_get_by_code_not_found(db_session: AsyncSession) -> None:
    repo = PlanRepository(db_session)
    result = await repo.get_by_code("nonexistent")
    assert result is None


async def test_list_active_excludes_inactive(db_session: AsyncSession) -> None:
    repo = PlanRepository(db_session)
    inactive = Plan(
        code="inactive_test",
        display_name="Test",
        duration_days=7,
        price_kopecks=100,
        is_active=False,
    )
    await repo.save(inactive)
    plans = await repo.list_active()
    codes = {p.code for p in plans}
    assert "inactive_test" not in codes

from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Subscription
from app.db.repositories.plan_repo import PlanRepository
from app.db.repositories.subscription_repo import SubscriptionRepository
from app.db.repositories.user_repo import UserRepository
from app.domain.enums import SubscriptionStatus


async def _create_user(session: AsyncSession, telegram_id: int):
    return await UserRepository(session).upsert(telegram_id, None, None)


async def _get_plan(session: AsyncSession):
    return await PlanRepository(session).get_by_code("m1")


async def test_get_active_for_user_found(db_session: AsyncSession) -> None:
    user = await _create_user(db_session, 200001)
    plan = await _get_plan(db_session)
    sub = Subscription(
        user_id=user.id,
        plan_id=plan.id,
        status=SubscriptionStatus.ACTIVE,
        expires_at=datetime.now(tz=timezone.utc) + timedelta(days=30),
    )
    repo = SubscriptionRepository(db_session)
    await repo.save(sub)
    found = await repo.get_active_for_user(user.id)
    assert found is not None
    assert found.id == sub.id


async def test_get_active_for_user_none_when_expired(db_session: AsyncSession) -> None:
    user = await _create_user(db_session, 200002)
    plan = await _get_plan(db_session)
    sub = Subscription(
        user_id=user.id,
        plan_id=plan.id,
        status=SubscriptionStatus.EXPIRED,
        expires_at=datetime.now(tz=timezone.utc) - timedelta(days=1),
    )
    repo = SubscriptionRepository(db_session)
    await repo.save(sub)
    found = await repo.get_active_for_user(user.id)
    assert found is None


async def test_list_expired_due_returns_overdue(db_session: AsyncSession) -> None:
    user = await _create_user(db_session, 200003)
    plan = await _get_plan(db_session)
    # истёкшая по времени, но статус ещё active
    sub = Subscription(
        user_id=user.id,
        plan_id=plan.id,
        status=SubscriptionStatus.ACTIVE,
        expires_at=datetime.now(tz=timezone.utc) - timedelta(hours=1),
    )
    repo = SubscriptionRepository(db_session)
    await repo.save(sub)
    expired = await repo.list_expired_due()
    ids = [s.id for s in expired]
    assert sub.id in ids


async def test_list_expired_due_excludes_no_expiry(db_session: AsyncSession) -> None:
    user = await _create_user(db_session, 200004)
    plan = await _get_plan(db_session)
    # бессрочная подписка — не должна попасть в expired
    sub = Subscription(
        user_id=user.id,
        plan_id=plan.id,
        status=SubscriptionStatus.ACTIVE,
        expires_at=None,
    )
    repo = SubscriptionRepository(db_session)
    await repo.save(sub)
    expired = await repo.list_expired_due()
    ids = [s.id for s in expired]
    assert sub.id not in ids


async def test_list_expired_due_excludes_future(db_session: AsyncSession) -> None:
    user = await _create_user(db_session, 200005)
    plan = await _get_plan(db_session)
    sub = Subscription(
        user_id=user.id,
        plan_id=plan.id,
        status=SubscriptionStatus.ACTIVE,
        expires_at=datetime.now(tz=timezone.utc) + timedelta(days=10),
    )
    repo = SubscriptionRepository(db_session)
    await repo.save(sub)
    expired = await repo.list_expired_due()
    ids = [s.id for s in expired]
    assert sub.id not in ids

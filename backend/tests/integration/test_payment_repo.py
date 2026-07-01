import uuid

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Payment, PaymentEvent
from app.db.repositories.payment_event_repo import PaymentEventRepository
from app.db.repositories.payment_repo import PaymentRepository
from app.db.repositories.plan_repo import PlanRepository
from app.db.repositories.user_repo import UserRepository
from app.domain.enums import PaymentProvider, PaymentStatus


async def _make_payment(session: AsyncSession) -> Payment:
    user = await UserRepository(session).upsert(300001, None, None)
    plan = await PlanRepository(session).get_by_code("m1")
    payment = Payment(
        user_id=user.id,
        plan_id=plan.id,
        provider=PaymentProvider.ROBOKASSA,
        status=PaymentStatus.PENDING,
        amount_kopecks=20000,
        idempotency_key=str(uuid.uuid4()),
    )
    await PaymentRepository(session).save(payment)
    return payment


async def test_get_by_inv_id(db_session: AsyncSession) -> None:
    payment = await _make_payment(db_session)
    assert payment.inv_id is not None
    repo = PaymentRepository(db_session)
    found = await repo.get_by_inv_id(payment.inv_id)
    assert found is not None
    assert found.id == payment.id


async def test_get_by_idempotency_key(db_session: AsyncSession) -> None:
    key = str(uuid.uuid4())
    user = await UserRepository(db_session).upsert(300002, None, None)
    plan = await PlanRepository(db_session).get_by_code("m3")
    payment = Payment(
        user_id=user.id,
        plan_id=plan.id,
        provider=PaymentProvider.ROBOKASSA,
        status=PaymentStatus.PENDING,
        amount_kopecks=45000,
        idempotency_key=key,
    )
    await PaymentRepository(db_session).save(payment)
    found = await PaymentRepository(db_session).get_by_idempotency_key(key)
    assert found is not None
    assert found.idempotency_key == key


async def test_get_by_idempotency_key_not_found(db_session: AsyncSession) -> None:
    repo = PaymentRepository(db_session)
    result = await repo.get_by_idempotency_key("nonexistent-key")
    assert result is None


async def test_payment_inv_id_is_generated(db_session: AsyncSession) -> None:
    p1 = await _make_payment(db_session)
    user2 = await UserRepository(db_session).upsert(300003, None, None)
    plan = await PlanRepository(db_session).get_by_code("m1")
    p2 = Payment(
        user_id=user2.id,
        plan_id=plan.id,
        provider=PaymentProvider.ROBOKASSA,
        status=PaymentStatus.PENDING,
        amount_kopecks=20000,
        idempotency_key=str(uuid.uuid4()),
    )
    await PaymentRepository(db_session).save(p2)
    assert p1.inv_id != p2.inv_id
    assert p2.inv_id > p1.inv_id


async def test_payment_event_exists_by_provider_event(db_session: AsyncSession) -> None:
    repo = PaymentEventRepository(db_session)
    payment = await _make_payment(db_session)
    await repo.create(
        payment_id=payment.id,
        provider="robokassa",
        event_type="payment.success",
        provider_event_id="inv-999",
        raw_payload={"InvId": 999},
    )
    assert await repo.exists_by_provider_event("robokassa", "inv-999")
    assert not await repo.exists_by_provider_event("robokassa", "inv-other")
    assert not await repo.exists_by_provider_event("other_provider", "inv-999")

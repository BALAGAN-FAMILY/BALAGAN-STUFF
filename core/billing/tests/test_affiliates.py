from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import Session

from billing.database import Base
from billing.models import Customer, PartnerTransaction, Plan
from billing.provider import RefundSnapshot, TestProvider
from billing.service import BillingError, BillingService


def _service() -> tuple[Session, BillingService]:
    engine = create_engine("sqlite+pysqlite:///:memory:")
    Base.metadata.create_all(engine)
    session = Session(engine, expire_on_commit=False)
    session.add(
        Plan(
            code="m1",
            display_name="Month",
            access_tier="regions",
            duration_days=30,
            price_kopecks=30_000,
            sort_order=1,
        )
    )
    session.commit()
    return session, BillingService(session, TestProvider("https://pay.example", "key"))


def test_referral_is_set_once_and_invalid_or_self_referral_is_ignored() -> None:
    session, service = _service()
    first = service.create_partner(
        telegram_id=100,
        name="First",
        ref_code="first",
        promo_code="FIRST",
        commission_basis_points=2_000,
    )
    second = service.create_partner(
        telegram_id=200,
        name="Second",
        ref_code="second",
        promo_code="SECOND",
        commission_basis_points=2_000,
    )

    customer = service.upsert_customer(300, "new", "New", "first")
    assert customer.partner_id == first.id
    assert service.upsert_customer(300, "new", "New", "second").partner_id == first.id
    assert service.upsert_customer(301, None, None, "missing").partner_id is None
    assert service.upsert_customer(100, None, None, "first").partner_id is None
    assert second.id != first.id
    session.close()


def test_admin_created_customer_can_be_attributed_on_first_real_start() -> None:
    session, service = _service()
    partner = service.create_partner(
        telegram_id=100,
        name="Partner",
        ref_code="partner",
        promo_code=None,
        commission_basis_points=2_000,
    )
    customer = service.upsert_customer(300, None, None, mark_started=False)
    assert customer.first_started_at is None
    customer = service.upsert_customer(300, "new", "New", "partner")
    assert customer.partner_id == partner.id
    assert customer.first_started_at is not None
    session.close()


def test_recurring_rewards_are_idempotent_and_use_paid_kopecks() -> None:
    session, service = _service()
    partner = service.create_partner(
        telegram_id=100,
        name="Partner",
        ref_code="partner",
        promo_code="PARTNER",
        commission_basis_points=2_000,
    )
    service.upsert_customer(300, None, None, "partner")

    first, _ = service.create_order(300, "m1", "affiliate-order-1")
    service.confirm_test_payment(first.id, service.provider.token(first.id))
    service.confirm_test_payment(first.id, service.provider.token(first.id))
    second, _ = service.create_order(300, "m1", "affiliate-order-2")
    service.confirm_test_payment(second.id, service.provider.token(second.id))

    rewards = list(
        session.scalars(
            select(PartnerTransaction).where(PartnerTransaction.type == "reward")
        )
    )
    assert [item.amount_kopecks for item in rewards] == [6_000, 6_000]
    stats = service.partner_stats(partner)
    assert stats["successful_payments"] == 2
    assert stats["revenue_kopecks"] == 60_000
    assert stats["balance_kopecks"] == 12_000
    session.close()


def test_partner_promo_is_immutable_and_inactive_partner_is_rejected() -> None:
    session, service = _service()
    partner = service.create_partner(
        telegram_id=100,
        name="Partner",
        ref_code="partner",
        promo_code="PARTNER",
        commission_basis_points=2_000,
    )
    customer = service.upsert_customer(300, None, None)
    assert service.apply_partner_promo(300, "partner") is True
    assert service.apply_partner_promo(300, "partner") is False
    assert customer.partner_id == partner.id

    service.set_partner_active("partner", False)
    service.upsert_customer(301, None, None)
    try:
        service.apply_partner_promo(301, "partner")
    except BillingError as exc:
        assert "not found" in str(exc)
    else:
        raise AssertionError("inactive promo must not be accepted")
    session.close()


def test_refund_reverses_reward_once_and_customer_without_partner_has_no_reward() -> (
    None
):
    session, service = _service()
    service.create_partner(
        telegram_id=100,
        name="Partner",
        ref_code="partner",
        promo_code=None,
        commission_basis_points=2_000,
    )
    service.upsert_customer(300, None, None, "partner")
    order, _ = service.create_order(300, "m1", "affiliate-refund-1")
    service.confirm_test_payment(order.id, service.provider.token(order.id))
    refund = RefundSnapshot(
        refund_id="refund-1",
        payment_id=order.provider_payment_id or "",
        status="succeeded",
        amount_kopecks=30_000,
        currency="RUB",
    )
    service._apply_refund(refund)
    service._apply_refund(refund)

    service.upsert_customer(400, None, None)
    plain, _ = service.create_order(400, "m1", "plain-order-1")
    service.confirm_test_payment(plain.id, service.provider.token(plain.id))

    assert session.scalar(select(func.count(PartnerTransaction.id))) == 2
    assert session.scalar(select(func.sum(PartnerTransaction.amount_kopecks))) == 0
    assert (
        session.scalar(select(Customer.partner_id).where(Customer.telegram_id == 400))
        is None
    )
    session.close()


def test_partial_refunds_use_cumulative_rounding() -> None:
    session, service = _service()
    service.create_partner(
        telegram_id=100,
        name="Partner",
        ref_code="partner",
        promo_code=None,
        commission_basis_points=3_333,
    )
    service.upsert_customer(300, None, None, "partner")
    order, _ = service.create_order(300, "m1", "partial-refund-1")
    service.confirm_test_payment(order.id, service.provider.token(order.id))

    for refund_id, amount in (("partial-1", 10_000), ("partial-2", 20_000)):
        service._apply_refund(
            RefundSnapshot(
                refund_id=refund_id,
                payment_id=order.provider_payment_id or "",
                status="succeeded",
                amount_kopecks=amount,
                currency="RUB",
            )
        )

    assert session.scalar(select(func.sum(PartnerTransaction.amount_kopecks))) == 0
    session.close()

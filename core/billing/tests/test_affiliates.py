import pytest
from pydantic import ValidationError
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import Session

from billing.database import Base
from billing.models import Customer, PaymentEvent, Plan
from billing.provider import RefundSnapshot, TestProvider
from billing.schemas import PartnerRequest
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
            price_rubles=300,
            sort_order=1,
        )
    )
    session.commit()
    return session, BillingService(session, TestProvider("https://pay.example", "key"))


def test_partner_schema_has_no_financial_fields_or_ledger() -> None:
    request = PartnerRequest(
        telegram_id=100,
        name="Partner",
        ref_code="partner",
        promo_code="PARTNER",
    )
    assert request.model_dump() == {
        "telegram_id": 100,
        "name": "Partner",
        "ref_code": "partner",
        "promo_code": "PARTNER",
    }
    assert "partner_transactions" not in Base.metadata.tables
    with pytest.raises(ValidationError):
        PartnerRequest(
            telegram_id=100,
            name="Partner",
            ref_code="partner",
            promo_code=None,
            commission_basis_points=2_000,
        )


def test_referral_is_set_once_and_invalid_or_self_referral_is_ignored() -> None:
    session, service = _service()
    first = service.create_partner(
        telegram_id=100, name="First", ref_code="first", promo_code="FIRST"
    )
    second = service.create_partner(
        telegram_id=200, name="Second", ref_code="second", promo_code="SECOND"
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
        telegram_id=100, name="Partner", ref_code="partner", promo_code=None
    )
    customer = service.upsert_customer(300, None, None, mark_started=False)
    assert customer.first_started_at is None
    customer = service.upsert_customer(300, "new", "New", "partner")
    assert customer.partner_id == partner.id
    assert customer.first_started_at is not None
    session.close()


def test_partner_promo_is_immutable_and_inactive_partner_is_rejected() -> None:
    session, service = _service()
    partner = service.create_partner(
        telegram_id=100,
        name="Partner",
        ref_code="partner",
        promo_code="PARTNER",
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


def test_stats_count_users_and_only_their_first_paid_purchase() -> None:
    session, service = _service()
    partner = service.create_partner(
        telegram_id=100, name="Partner", ref_code="partner", promo_code="SALE20"
    )
    service.upsert_customer(300, None, None, "partner")
    service.upsert_customer(301, None, None, "partner")
    service.upsert_customer(300, "updated", None, "partner")
    service.upsert_customer(302, None, None)

    service.create_discount_promo(
        actor_telegram_id=100,
        code="SALE20",
        discount_percent=20,
        duration_hours=24,
        max_redemptions=10,
    )
    service.apply_promo_code(300, "SALE20")
    first_order, _ = service.create_order(300, "m1", "first-purchase")
    service.confirm_test_payment(first_order.id, service.provider.token(first_order.id))
    renewal, _ = service.create_order(300, "m1", "renewal")
    service.confirm_test_payment(renewal.id, service.provider.token(renewal.id))
    second_customer_order, _ = service.create_order(301, "m1", "second-customer")
    service.confirm_test_payment(
        second_customer_order.id,
        service.provider.token(second_customer_order.id),
    )
    pre_referral_order, _ = service.create_order(302, "m1", "before-referral")
    service.confirm_test_payment(
        pre_referral_order.id,
        service.provider.token(pre_referral_order.id),
    )
    service.apply_promo_code(302, "SALE20")

    assert service.partner_stats(partner) == {
        "partner_id": partner.id,
        "telegram_id": 100,
        "name": "Partner",
        "ref_code": "partner",
        "promo_code": "SALE20",
        "is_active": True,
        "referred_users": 3,
        "paying_referred_users": 2,
        "first_purchase_total_rubles": 540,
    }
    session.close()


def test_partner_can_be_deleted_only_without_referred_users() -> None:
    session, service = _service()
    empty = service.create_partner(
        telegram_id=100,
        name="Empty",
        ref_code="empty",
        promo_code="EMPTY",
    )
    assert service.delete_partner("empty") == "empty"
    assert session.get(type(empty), empty.id) is None

    service.create_partner(
        telegram_id=200,
        name="Used",
        ref_code="used",
        promo_code="USED",
    )
    service.upsert_customer(300, "referred", "Referred", "used")
    with pytest.raises(BillingError, match="has referred users"):
        service.delete_partner("used")
    assert service._partner_by_ref("used").is_active is True
    session.close()


def test_refund_stays_idempotent_without_partner_finance() -> None:
    session, service = _service()
    service.create_partner(
        telegram_id=100, name="Partner", ref_code="partner", promo_code=None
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

    assert (
        session.scalar(
            select(func.count(PaymentEvent.id)).where(
                PaymentEvent.event_type == "refund.succeeded"
            )
        )
        == 1
    )
    assert (
        session.scalar(select(Customer.partner_id).where(Customer.telegram_id == 300))
        is not None
    )
    session.close()

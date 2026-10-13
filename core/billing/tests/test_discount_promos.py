from datetime import timedelta

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from billing.database import Base
from billing.models import Customer, DiscountPromo, Plan, PromoRedemption, now_utc
from billing.provider import PaymentSnapshot, TestProvider
from billing.service import BillingError, BillingService


def _service() -> tuple[Session, BillingService, TestProvider]:
    engine = create_engine("sqlite+pysqlite:///:memory:")
    Base.metadata.create_all(engine)
    session = Session(engine, expire_on_commit=False)
    session.add(
        Plan(
            code="reg_d5_m1",
            display_name="Regions",
            access_tier="regions",
            duration_days=30,
            price_rubles=300,
            sort_order=1,
        )
    )
    session.commit()
    provider = TestProvider("https://pay.example", "key")
    return session, BillingService(session, provider), provider


def _promo(service: BillingService, **overrides) -> DiscountPromo:
    values = {
        "actor_telegram_id": 100,
        "code": "SALE20",
        "discount_percent": 20,
        "duration_hours": 48,
        "max_redemptions": 10,
    }
    values.update(overrides)
    return service.create_discount_promo(**values)


def test_discount_and_partner_attribution_work_in_parallel() -> None:
    session, service, _ = _service()
    partner = service.create_partner(
        telegram_id=100, name="Partner", ref_code="partner", promo_code="SALE20"
    )
    promo = _promo(service)
    customer = service.upsert_customer(200, None, None)

    result = service.apply_promo_code(200, "sale20")

    assert result["partner_status"] == "applied"
    assert result["discount"]["discount_percent"] == 20
    assert customer.partner_id == partner.id
    assert customer.selected_discount_promo_id == promo.id
    session.close()


def test_selected_discount_is_snapshotted_and_reserved_on_order() -> None:
    session, service, _ = _service()
    promo = _promo(service, max_redemptions=1)
    service.upsert_customer(200, None, None)
    service.apply_promo_code(200, promo.code)

    order, _ = service.create_order(200, "reg_d5_m1", "discount-order-1")

    assert order.base_amount_rubles == 300
    assert order.discount_amount_rubles == 60
    assert order.amount_rubles == 240
    assert order.discount_promo_id == promo.id
    assert promo.redemption_count == 1
    redemption = session.scalar(select(PromoRedemption))
    assert redemption is not None and redemption.status == "reserved"
    customer = session.scalar(select(Customer).where(Customer.telegram_id == 200))
    assert customer is not None and customer.selected_discount_promo_id is None

    service.upsert_customer(201, None, None)
    with pytest.raises(BillingError, match="limit reached"):
        service.apply_promo_code(201, promo.code)
    session.close()


def test_plan_prices_preview_selected_discount_and_reset_after_order() -> None:
    session, service, _ = _service()
    promo = _promo(service)
    service.upsert_customer(200, None, None)
    service.apply_promo_code(200, promo.code)

    discounted = service.list_plan_prices(200)[0]
    assert discounted["price_rubles"] == 300
    assert discounted["discounted_price_rubles"] == 240
    assert discounted["discount_percent"] == 20

    service.create_order(200, "reg_d5_m1", "discount-preview-order")

    ordinary = service.list_plan_prices(200)[0]
    assert ordinary["price_rubles"] == 300
    assert ordinary["discounted_price_rubles"] is None
    assert ordinary["discount_percent"] is None

    service.upsert_customer(201, None, None)
    service.apply_promo_code(201, promo.code)
    promo.is_active = False
    session.commit()
    unavailable = service.list_plan_prices(201)[0]
    assert unavailable["discounted_price_rubles"] is None
    ordinary_order, _ = service.create_order(
        201, "reg_d5_m1", "unavailable-discount-order"
    )
    assert ordinary_order.amount_rubles == 300
    assert ordinary_order.discount_promo_id is None
    session.close()


def test_discount_is_single_use_per_customer_and_consumed_on_payment() -> None:
    session, service, provider = _service()
    promo = _promo(service)
    service.upsert_customer(200, None, None)
    service.apply_promo_code(200, promo.code)
    order, _ = service.create_order(200, "reg_d5_m1", "discount-order-2")

    service.confirm_test_payment(order.id, provider.token(order.id))

    redemption = session.scalar(select(PromoRedemption))
    assert redemption is not None and redemption.status == "consumed"
    with pytest.raises(BillingError, match="already used"):
        service.apply_promo_code(200, promo.code)
    session.close()


def test_canceled_payment_releases_limit_for_another_customer() -> None:
    session, service, _ = _service()
    promo = _promo(service, max_redemptions=1)
    service.upsert_customer(200, None, None)
    service.apply_promo_code(200, promo.code)
    order, _ = service.create_order(200, "reg_d5_m1", "discount-order-3")

    service._apply_payment(
        order,
        PaymentSnapshot(
            payment_id=order.provider_payment_id or "",
            status="canceled",
            paid=False,
            amount_kopecks=order.amount_rubles * 100,
            currency="RUB",
            order_id=str(order.id),
            checkout_url=None,
            test=True,
        ),
    )

    assert promo.redemption_count == 0
    redemption = session.scalar(select(PromoRedemption))
    assert redemption is not None and redemption.status == "released"
    service.upsert_customer(201, None, None)
    assert service.apply_promo_code(201, promo.code)["discount"]["status"] == (
        "selected"
    )
    session.close()


def test_expired_disabled_and_overused_promos_are_rejected() -> None:
    session, service, _ = _service()
    promo = _promo(service)
    service.upsert_customer(200, None, None)
    promo.valid_until = now_utc() - timedelta(seconds=1)
    session.commit()
    with pytest.raises(BillingError, match="inactive or expired"):
        service.apply_promo_code(200, promo.code)

    service.update_discount_promo(promo.id, duration_hours=1, is_active=False)
    with pytest.raises(BillingError, match="inactive or expired"):
        service.apply_promo_code(200, promo.code)
    session.close()


def test_expired_discount_does_not_block_independent_partner_attribution() -> None:
    session, service, _ = _service()
    partner = service.create_partner(
        telegram_id=100,
        name="Partner",
        ref_code="partner",
        promo_code="BOTH",
    )
    promo = _promo(service, code="BOTH")
    promo.valid_until = now_utc() - timedelta(seconds=1)
    service.upsert_customer(200, None, None)
    session.commit()

    result = service.apply_promo_code(200, "both")

    customer = session.scalar(select(Customer).where(Customer.telegram_id == 200))
    assert result == {"partner_status": "applied", "discount": None}
    assert customer is not None and customer.partner_id == partner.id
    assert customer.selected_discount_promo_id is None
    session.close()


def test_admin_can_edit_duration_limit_and_discount() -> None:
    session, service, _ = _service()
    promo = _promo(service)
    before = promo.valid_until

    updated = service.update_discount_promo(
        promo.id,
        discount_percent=35,
        duration_hours=72,
        max_redemptions=500,
    )

    assert updated.discount_percent == 35
    assert updated.duration_hours == 72
    assert updated.max_redemptions == 500
    assert updated.valid_until > before
    session.close()


def test_zero_duration_promo_is_permanent_and_can_be_selected() -> None:
    session, service, _ = _service()
    promo = _promo(service, duration_hours=0)
    service.upsert_customer(200, None, None)

    result = service.apply_promo_code(200, promo.code)

    assert promo.duration_hours == 0
    assert promo.valid_until is None
    assert result["discount"]["status"] == "selected"
    session.close()


def test_editing_duration_to_zero_makes_existing_promo_permanent() -> None:
    session, service, _ = _service()
    promo = _promo(service)

    updated = service.update_discount_promo(promo.id, duration_hours=0)

    assert updated.duration_hours == 0
    assert updated.valid_until is None
    session.close()

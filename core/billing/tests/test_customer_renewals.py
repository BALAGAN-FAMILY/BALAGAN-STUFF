from dataclasses import replace
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from test_billing import FakeCore, setup_billing
from test_yookassa import FakeYooKassa, _database, _settings

from billing.app import create_app
from billing.models import PaymentEvent, PromoRedemption, Subscription, now_utc
from billing.service import BillingError, BillingService, process_one_job


@pytest.mark.parametrize("expired", [False, True])
def test_paid_renewals_keep_link_and_accumulate_only_after_payment(expired):
    engine, sessions, provider = setup_billing()
    core = FakeCore()
    with sessions() as session:
        service = BillingService(session, provider)
        service.upsert_customer(123, "test", "Test")
        issued = service.create_admin_grant_order(123, "reg_m1", "initial-grant")
    assert process_one_job(sessions, core)
    with sessions() as session:
        service = BillingService(session, provider)
        sub = session.get(Subscription, issued.subscription_id)
        url = sub.subscription_url
        if expired:
            sub.status = "expired"
            sub.expires_at = now_utc() - timedelta(days=2)
            session.commit()
        original_expiry = sub.expires_at
        first, _ = service.create_order(
            123, "reg_m1", "paid-renew-first", subscription_id=sub.id
        )
        second, _ = service.create_order(
            123, "reg_m3", "paid-renew-second", subscription_id=sub.id
        )
        assert first.operation == second.operation == "renew"
        assert first.target_expires_at is None
        assert second.target_expires_at is None
        before = now_utc()
        service.confirm_test_payment(second.id, provider.token(second.id))
        second_target = second.target_expires_at
        if expired:
            assert second_target >= before + timedelta(days=90)
        else:
            assert second_target.replace(tzinfo=None) == original_expiry + timedelta(
                days=90
            )
        service.confirm_test_payment(first.id, provider.token(first.id))
        target = first.target_expires_at
        assert target.replace(tzinfo=None) == second_target.replace(
            tzinfo=None
        ) + timedelta(days=30)
        service.confirm_test_payment(first.id, provider.token(first.id))
        assert first.target_expires_at == target
    assert process_one_job(sessions, core)
    assert process_one_job(sessions, core)
    assert not process_one_job(sessions, core)
    with sessions() as session:
        subs = list(session.scalars(select(Subscription)))
        assert len(subs) == 1
        assert subs[0].id == issued.subscription_id
        assert subs[0].subscription_url == url
        assert subs[0].expires_at == target.replace(tzinfo=None)
    assert len(core.creates) == 1
    assert len(core.renewals) == 2
    engine.dispose()


def test_renewal_rejects_foreign_wrong_tier_and_unavailable_subscriptions():
    engine, sessions, provider = setup_billing()
    core = FakeCore()
    with sessions() as session:
        service = BillingService(session, provider)
        service.upsert_customer(123, "test", "Test")
        service.upsert_customer(456, "other", "Other")
        issued = service.create_admin_grant_order(123, "reg_m1", "initial-grant")
    assert process_one_job(sessions, core)
    with sessions() as session:
        service = BillingService(session, provider)
        with pytest.raises(BillingError, match="subscription not found"):
            service.create_order(
                456,
                "reg_m1",
                "foreign-subscription",
                subscription_id=issued.subscription_id,
            )
        with pytest.raises(BillingError, match="access tier"):
            service.create_order(
                123,
                "std_m1",
                "wrong-tier-request",
                subscription_id=issued.subscription_id,
            )
        sub = session.get(Subscription, issued.subscription_id)
        sub.status = "suspended"
        session.commit()
        with pytest.raises(BillingError, match="cannot be renewed"):
            service.create_order(
                123, "reg_m1", "suspended-request", subscription_id=sub.id
            )
        sub.status = "active"
        sub.core_subscription_id = None
        session.commit()
        with pytest.raises(BillingError, match="not provisioned"):
            service.create_order(
                123, "reg_m1", "unprovisioned-request", subscription_id=sub.id
            )
    engine.dispose()


def test_idempotency_preserves_intent_and_intentional_new_purchase_still_works():
    engine, sessions, provider = setup_billing()
    core = FakeCore()
    with sessions() as session:
        service = BillingService(session, provider)
        service.upsert_customer(123, "test", "Test")
        issued = service.create_admin_grant_order(123, "reg_m1", "initial-grant")
    assert process_one_job(sessions, core)
    with sessions() as session:
        service = BillingService(session, provider)
        order, _ = service.create_order(
            123, "reg_m1", "same-request-key", subscription_id=issued.subscription_id
        )
        repeated, _ = service.create_order(
            123, "reg_m1", "same-request-key", subscription_id=issued.subscription_id
        )
        assert repeated.id == order.id
        with pytest.raises(BillingError, match="different order"):
            service.create_order(123, "reg_m1", "same-request-key")
        new, _ = service.create_order(123, "reg_m1", "explicit-new-purchase")
        service.confirm_test_payment(new.id, provider.token(new.id))
        assert new.operation == "issue"
        assert new.subscription_id != issued.subscription_id
    engine.dispose()


def test_public_api_yookassa_renewal_with_discount_and_duplicate_webhook():
    engine, sessions = _database()
    provider = FakeYooKassa()
    core = FakeCore()
    with sessions() as session:
        service = BillingService(session, provider)
        service.upsert_customer(123456789, "test", "Test")
        first = service.create_admin_grant_order(123456789, "reg_m1", "grant-first-sub")
    assert process_one_job(sessions, core)
    with sessions() as session:
        service = BillingService(session, provider)
        second = service.create_admin_grant_order(
            123456789, "reg_m1", "grant-second-sub"
        )
    assert process_one_job(sessions, core)
    with sessions() as session:
        service = BillingService(session, provider)
        first_sub = session.get(Subscription, first.subscription_id)
        second_sub = session.get(Subscription, second.subscription_id)
        first_expiry = first_sub.expires_at
        second_expiry = second_sub.expires_at
        first_url = first_sub.subscription_url
        service.create_discount_promo(
            actor_telegram_id=999,
            code="SALE20",
            discount_percent=20,
            duration_hours=24,
            max_redemptions=10,
        )
        service.apply_promo_code(123456789, "SALE20")
    client = TestClient(
        create_app(
            _settings(), engine=engine, core_client=core, payment_provider=provider
        )
    )
    headers = {"X-Service-Key": "service-key"}
    payload = {
        "telegram_id": 123456789,
        "plan_code": "reg_m1",
        "idempotency_key": "api-renewal-intent",
        "subscription_id": first.subscription_id,
    }
    response = client.post("/api/v1/orders", json=payload, headers=headers)
    assert response.status_code == 200, response.text
    order = response.json()
    assert order["operation"] == "renew"
    assert order["subscription_id"] == first.subscription_id
    assert order["amount_rubles"] == 240
    assert order["discount_amount_rubles"] == 60
    assert order["target_expires_at"] is None
    assert (
        client.post("/api/v1/orders", json=payload, headers=headers).json()["order_id"]
        == order["order_id"]
    )
    assert provider.creates == 1
    provider.payment = replace(
        provider.payment, status="succeeded", paid=True, checkout_url=None
    )
    webhook = {
        "type": "notification",
        "event": "payment.succeeded",
        "object": {"id": "yk-payment-1"},
    }
    assert client.post("/webhooks/yookassa", json=webhook).status_code == 200
    assert client.post("/webhooks/yookassa", json=webhook).status_code == 200
    with sessions() as session:
        assert (
            len(
                list(
                    session.scalars(
                        select(PaymentEvent).where(
                            PaymentEvent.event_type == "payment.succeeded"
                        )
                    )
                )
            )
            == 1
        )
        assert session.scalar(select(PromoRedemption)).status == "consumed"
    assert process_one_job(sessions, core)
    assert not process_one_job(sessions, core)
    with sessions() as session:
        subs = list(session.scalars(select(Subscription).order_by(Subscription.id)))
        assert len(subs) == 2
        assert subs[0].subscription_url == first_url
        assert subs[0].expires_at == first_expiry + timedelta(days=30)
        assert subs[1].expires_at == second_expiry
    assert core.renewals[-1]["subscription_id"] == 1
    assert len(core.creates) == 2
    engine.dispose()


def test_revocation_after_checkout_does_not_reactivate_access():
    engine, sessions, provider = setup_billing()
    core = FakeCore()
    with sessions() as session:
        service = BillingService(session, provider)
        service.upsert_customer(123, "test", "Test")
        issued = service.create_admin_grant_order(123, "reg_m1", "initial-grant")
    assert process_one_job(sessions, core)
    with sessions() as session:
        service = BillingService(session, provider)
        order, _ = service.create_order(
            123,
            "reg_m1",
            "renew-before-suspension",
            subscription_id=issued.subscription_id,
        )
        subscription = session.get(Subscription, issued.subscription_id)
        subscription.status = "suspended"
        session.commit()
        with pytest.raises(BillingError, match="cannot be renewed"):
            service.confirm_test_payment(order.id, provider.token(order.id))
        session.rollback()
        assert session.get(Subscription, issued.subscription_id).status == "suspended"
    assert not process_one_job(sessions, core)
    assert not core.renewals
    engine.dispose()

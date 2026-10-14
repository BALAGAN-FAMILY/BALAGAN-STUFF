from __future__ import annotations

import json
from dataclasses import replace

import httpx
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.pool import StaticPool
from test_billing import FakeCore

from billing.app import create_app
from billing.config import Settings
from billing.database import Base, create_session_factory
from billing.models import Order, PaymentEvent, ProvisionJob
from billing.plans import seed_plans
from billing.provider import PaymentSnapshot, YooKassaProvider
from billing.service import BillingService

_SYNTHETIC_SECRET = "synthetic-value"  # noqa: S105


class FakeYooKassa:
    name = "yookassa"

    def __init__(self) -> None:
        self.payment: PaymentSnapshot | None = None
        self.creates = 0
        self.gets = 0

    def create_payment(
        self,
        *,
        order_id: str,
        amount_kopecks: int,
        currency: str,
        description: str,
    ) -> PaymentSnapshot:
        del description
        self.creates += 1
        self.payment = PaymentSnapshot(
            payment_id="yk-payment-1",
            status="pending",
            paid=False,
            amount_kopecks=amount_kopecks,
            currency=currency,
            order_id=order_id,
            checkout_url="https://yookassa.example/checkout/1",
            test=False,
        )
        return self.payment

    def get_payment(self, payment_id: str) -> PaymentSnapshot:
        self.gets += 1
        assert self.payment is not None
        assert payment_id == self.payment.payment_id
        return self.payment

    def close(self) -> None:
        pass


def _database():
    engine = create_engine(
        "sqlite+pysqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    sessions = create_session_factory(engine)
    with sessions() as session:
        seed_plans(session)
    return engine, sessions


def _settings() -> Settings:
    return Settings(
        app_env="production",
        database_url="sqlite+pysqlite://",
        public_url="https://core.example/billing",
        service_api_key="service-key",
        provider="yookassa",
        yookassa_shop_id="123456",
        yookassa_secret_key=_SYNTHETIC_SECRET,
        core_admin_key="core-key",
        worker_interval_seconds=60,
    )


def test_yookassa_adapter_creates_idempotent_redirect_payment() -> None:
    captured: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        captured.append(request)
        payload = json.loads(request.content)
        return httpx.Response(
            200,
            json={
                "id": "payment-1",
                "status": "pending",
                "paid": False,
                "amount": payload["amount"],
                "confirmation": {
                    "type": "redirect",
                    "confirmation_url": "https://yookassa.example/pay/1",
                },
                "metadata": payload["metadata"],
                "test": False,
            },
        )

    client = httpx.Client(
        base_url="https://api.yookassa.test/v3",
        auth=("123456", _SYNTHETIC_SECRET),
        transport=httpx.MockTransport(handler),
    )
    provider = YooKassaProvider(
        shop_id="unused",
        secret_key=_SYNTHETIC_SECRET,
        return_url="https://t.me/balagan_vpn_bot",
        client=client,
    )
    payment = provider.create_payment(
        order_id="00000000-0000-4000-8000-000000000001",
        amount_kopecks=20_000,
        currency="RUB",
        description="BALAGAN VPN: 30 days",
    )

    request = captured[0]
    body = json.loads(request.content)
    assert request.headers["Idempotence-Key"] == payment.order_id
    assert request.headers["Authorization"].startswith("Basic ")
    assert body["amount"] == {"value": "200.00", "currency": "RUB"}
    assert body["capture"] is True
    assert body["confirmation"] == {
        "type": "redirect",
        "return_url": "https://t.me/balagan_vpn_bot",
    }
    assert payment.checkout_url == "https://yookassa.example/pay/1"
    assert payment.test is False
    client.close()


def test_succeeded_payment_is_verified_and_enqueued_exactly_once() -> None:
    engine, sessions = _database()
    provider = FakeYooKassa()
    with sessions() as session:
        service = BillingService(session, provider)
        service.upsert_customer(123456789, "tester", "Test User")
        order, checkout = service.create_order(123456789, "reg_d5_m1", "live-order-1")
        repeated, repeated_checkout = service.create_order(
            123456789, "reg_d5_m1", "live-order-1"
        )
        assert checkout == "https://yookassa.example/checkout/1"
        assert repeated.id == order.id
        assert repeated_checkout == checkout
        assert provider.creates == 1
        assert provider.payment is not None
        provider.payment = replace(
            provider.payment,
            status="succeeded",
            paid=True,
            checkout_url=None,
        )
        reconciled, _ = service.reconcile_order(order.id)
        repeated = service.reconcile_provider_payment("yk-payment-1")
        assert reconciled.status == "paid"
        assert repeated is not None and repeated.status == "paid"
        assert len(list(session.scalars(select(PaymentEvent)))) == 1
        assert len(list(session.scalars(select(ProvisionJob)))) == 1
    engine.dispose()


def test_webhook_never_trusts_body_amount_and_rechecks_yookassa() -> None:
    engine, sessions = _database()
    provider = FakeYooKassa()
    with sessions() as session:
        service = BillingService(session, provider)
        service.upsert_customer(123456789, None, None)
        order, _ = service.create_order(123456789, "reg_d5_m1", "webhook-order-1")
        assert provider.payment is not None
        provider.payment = replace(
            provider.payment,
            status="succeeded",
            paid=True,
            amount_kopecks=1,
            checkout_url=None,
        )

    app = create_app(
        _settings(),
        engine=engine,
        core_client=FakeCore(),
        payment_provider=provider,
    )
    client = TestClient(app)
    forged = {
        "type": "notification",
        "event": "payment.succeeded",
        "object": {
            "id": "yk-payment-1",
            "status": "succeeded",
            "paid": True,
            "amount": {"value": "200.00", "currency": "RUB"},
        },
    }
    rejected = client.post("/webhooks/yookassa", json=forged)
    assert rejected.status_code == 409
    with sessions() as session:
        assert session.get(Order, order.id).status == "pending"  # type: ignore[union-attr]
        assert list(session.scalars(select(ProvisionJob))) == []

    assert provider.payment is not None
    provider.payment = replace(provider.payment, amount_kopecks=45_000)
    accepted = client.post("/webhooks/yookassa", json=forged)
    repeated = client.post("/webhooks/yookassa", json=forged)
    assert accepted.status_code == 200
    assert repeated.status_code == 200
    with sessions() as session:
        stored = session.get(Order, order.id)
        assert stored is not None and stored.status == "paid"
        assert len(list(session.scalars(select(PaymentEvent)))) == 1
        assert len(list(session.scalars(select(ProvisionJob)))) == 1
    engine.dispose()


def test_canceled_payment_cannot_provision() -> None:
    engine, sessions = _database()
    provider = FakeYooKassa()
    with sessions() as session:
        service = BillingService(session, provider)
        service.upsert_customer(123456789, None, None)
        order, _ = service.create_order(123456789, "reg_d5_m3", "canceled-order-1")
        assert provider.payment is not None
        provider.payment = replace(
            provider.payment,
            status="canceled",
            paid=False,
            checkout_url=None,
        )
        stored = service.reconcile_provider_payment("yk-payment-1")
        assert stored is not None and stored.status == "canceled"
        assert len(list(session.scalars(select(PaymentEvent)))) == 1
        assert list(session.scalars(select(ProvisionJob))) == []
    engine.dispose()


def test_admin_grant_does_not_create_external_payment() -> None:
    engine, sessions = _database()
    provider = FakeYooKassa()
    with sessions() as session:
        service = BillingService(session, provider)
        customer = service.upsert_customer(123456789, None, None)
        order = service.create_admin_grant_order(
            customer.telegram_id, "reg_d5_m6", "admin-grant-live-1"
        )
        assert order.provider == "admin"
        assert order.status == "paid"
        assert provider.creates == 0
    engine.dispose()

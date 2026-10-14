from datetime import UTC, datetime, timedelta

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.pool import StaticPool

from billing.app import create_app
from billing.config import Settings
from billing.database import Base, create_session_factory
from billing.models import (
    Customer,
    Notification,
    Subscription,
    SubscriptionReissue,
    now_utc,
)
from billing.plans import seed_plans
from billing.reissues import (
    process_one_reissue,
    schedule_device_overage_alerts,
    start_reissue,
)
from billing.service import BillingError


class FakeCore:
    def __init__(self, expiry: datetime) -> None:
        self.expiry = expiry
        self.ready = False
        self.prepares = 0
        self.activations = 0
        self.cancellations = 0
        self.violations = []

    def prepare_paid_reissue(self, subscription_id: int) -> dict:
        assert subscription_id == 91
        self.prepares += 1
        return {
            "replacement_subscription_id": 92,
            "replacement_url": "https://edge.example/subscription/new-token",
            "expires_at": self.expiry.isoformat(),
            "device_limit": 5,
            "access_tier": "regions",
        }

    def activate_paid_reissue(self, subscription_id: int) -> dict:
        assert subscription_id == 91
        self.activations += 1
        if not self.ready:
            request = httpx.Request("POST", "https://core.example/reissue")
            response = httpx.Response(
                409, json={"detail": "replacement not ready"}, request=request
            )
            raise httpx.HTTPStatusError("pending", request=request, response=response)
        return {
            "replacement_subscription_id": 92,
            "retire_at": (now_utc() + timedelta(minutes=5)).isoformat(),
        }

    def cancel_paid_reissue(self, subscription_id: int) -> dict:
        self.cancellations += 1
        return {"status": "cancelled"}

    def device_overages(self) -> list[dict]:
        return self.violations


def setup_state():
    engine = create_engine(
        "sqlite+pysqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    sessions = create_session_factory(engine)
    with sessions() as session:
        seed_plans(session)
        session.add_all(
            [
                Customer(telegram_id=101, username="customer"),
                Customer(telegram_id=202, is_admin=True),
            ]
        )
        session.add(
            Subscription(
                core_subscription_id=91,
                telegram_id=101,
                status="active",
                plan_code="reg_d5_m1",
                device_limit=5,
                legacy_pricing=True,
                subscription_url="https://edge.example/subscription/old-token",
                issued_at=now_utc(),
                expires_at=now_utc() + timedelta(days=10),
                issued_by="payment",
            )
        )
        session.commit()
    return engine, sessions


def test_reissue_waits_for_publication_then_clones_paid_terms() -> None:
    engine, sessions = setup_state()
    with sessions() as session:
        old = session.scalar(
            select(Subscription).where(Subscription.core_subscription_id == 91)
        )
        old_id, original_expiry = old.id, old.expires_at
        job = start_reissue(
            session, subscription_id=old_id, telegram_id=101, actor_telegram_id=202
        )
        assert job.status == "pending"
        assert (
            start_reissue(
                session, subscription_id=old_id, telegram_id=101, actor_telegram_id=202
            ).old_subscription_id
            == old_id
        )
        with pytest.raises(BillingError):
            start_reissue(
                session, subscription_id=old_id, telegram_id=999, actor_telegram_id=202
            )
    core = FakeCore(original_expiry)
    assert process_one_reissue(sessions, core)
    with sessions() as session:
        old = session.get(Subscription, old_id)
        job = session.get(SubscriptionReissue, old_id)
        assert old.status == "active"
        assert job.status == "awaiting_replica"
        job.available_at = now_utc() - timedelta(seconds=1)
        session.commit()
    core.ready = True
    assert process_one_reissue(sessions, core)
    with sessions() as session:
        old = session.get(Subscription, old_id)
        job = session.get(SubscriptionReissue, old_id)
        new = session.get(Subscription, job.replacement_subscription_id)
        assert old.status == "replaced"
        assert new.core_subscription_id == 92
        assert new.telegram_id == 101
        assert new.plan_code == "reg_d5_m1"
        assert new.device_limit == 5
        assert new.legacy_pricing is True
        assert new.expires_at == original_expiry
        assert new.subscription_url.endswith("/new-token")
        assert job.status == "done"
        notifications = list(
            session.scalars(
                select(Notification).where(Notification.kind == "subscription.reissued")
            )
        )
        assert len(notifications) == 1
        assert notifications[0].telegram_id == 101
    assert not process_one_reissue(sessions, core)
    assert core.prepares == 1
    engine.dispose()


def test_overage_alerts_are_deduplicated_by_moscow_day() -> None:
    engine, sessions = setup_state()
    core = FakeCore(now_utc() + timedelta(days=10))
    first = datetime(2026, 10, 13, 17, 0, tzinfo=UTC)
    core.violations = [
        {
            "subscription_id": 91,
            "telegram_id": 101,
            "kind": "regular",
            "device_count": 6,
            "device_limit": 5,
            "device_limit_exceeded_at": first.isoformat(),
        }
    ]
    assert schedule_device_overage_alerts(sessions, core, now=first) == 1
    assert schedule_device_overage_alerts(sessions, core, now=first) == 0
    midnight = datetime(2026, 10, 13, 21, 0, tzinfo=UTC)
    assert schedule_device_overage_alerts(sessions, core, now=midnight) == 1
    assert schedule_device_overage_alerts(sessions, core, now=midnight) == 0
    with sessions() as session:
        alerts = list(
            session.scalars(
                select(Notification).where(Notification.kind == "device.overage")
            )
        )
        assert len(alerts) == 2
        assert all(alert.telegram_id == 202 for alert in alerts)
    core.violations = []
    assert schedule_device_overage_alerts(sessions, core, now=midnight) == 0
    with sessions() as session:
        assert all(
            alert.status == "cancelled"
            for alert in session.scalars(
                select(Notification).where(Notification.kind == "device.overage")
            )
        )
    engine.dispose()


def test_reissue_and_overage_admin_api_require_current_admin() -> None:
    engine, sessions = setup_state()
    with sessions() as session:
        subscription_id = session.scalar(
            select(Subscription.id).where(Subscription.core_subscription_id == 91)
        )
    core = FakeCore(now_utc() + timedelta(days=10))
    core.violations = [
        {
            "subscription_id": 91,
            "telegram_id": 101,
            "kind": "regular",
            "device_count": 6,
            "device_limit": 5,
            "device_limit_exceeded_at": now_utc().isoformat(),
        }
    ]
    settings = Settings(
        app_env="test",
        database_url="sqlite+pysqlite://",
        public_url="https://billing.example",
        service_api_key="service-key",
        provider="test",
        test_signing_key="synthetic-signing-key",
        core_admin_key="core-key",
    )
    client = TestClient(create_app(settings, engine=engine, core_client=core))
    path = f"/internal/v1/admin/subscriptions/{subscription_id}/reissue"
    ordinary = {"X-Service-Key": "service-key", "X-Actor-Telegram-Id": "101"}
    admin = {"X-Service-Key": "service-key", "X-Actor-Telegram-Id": "202"}
    assert (
        client.post(path, headers=ordinary, json={"telegram_id": 101}).status_code
        == 403
    )
    assert (
        client.get("/internal/v1/admin/device-overages", headers=ordinary).status_code
        == 403
    )
    overages = client.get("/internal/v1/admin/device-overages", headers=admin)
    assert overages.status_code == 200
    assert overages.json()[0]["username"] == "customer"
    started = client.post(path, headers=admin, json={"telegram_id": 101})
    assert started.status_code == 202
    assert started.json()["status"] == "pending"
    assert (
        client.post(path, headers=admin, json={"telegram_id": 999}).status_code == 409
    )
    engine.dispose()

from __future__ import annotations

from datetime import timedelta

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import BigInteger, create_engine, select
from sqlalchemy.pool import StaticPool

from billing.app import create_app
from billing.config import Settings
from billing.core_client import CoreUser
from billing.database import Base, create_session_factory
from billing.models import (
    Customer,
    Notification,
    Order,
    Plan,
    ProvisionJob,
    Subscription,
    now_utc,
)
from billing.plans import DEFAULT_PLANS, LEGACY_RENEWAL_PLANS, seed_plans
from billing.provider import TestProvider
from billing.repair_redacted_subscriptions import repair_redacted_subscriptions
from billing.service import (
    BillingError,
    BillingService,
    expire_subscriptions,
    process_one_job,
    schedule_expiry_reminders,
)


class FakeCore:
    def __init__(self, failures: int = 0) -> None:
        self.failures = failures
        self.creates: list[dict] = []
        self.renewals: list[dict] = []
        self.suspensions: list[dict] = []
        self.user: CoreUser | None = None
        self.create_url: str | None = None
        self.refresh_requests: list[dict] = []
        self.device_resets: list[int] = []
        self.ready = True

    def is_subscription_ready(self, subscription_id: int) -> bool:
        return self.ready

    def get_user_by_telegram_id(self, telegram_id: int) -> CoreUser | None:
        _ = telegram_id
        return self.user

    def create_user(self, **kwargs) -> CoreUser:
        if self.failures:
            self.failures -= 1
            raise RuntimeError("temporary core failure")
        self.creates.append(kwargs)
        user_id = len(self.creates)
        self.user = CoreUser(
            subscription_id=user_id,
            status="active",
            expires_at=kwargs["expires_at"],
            subscription_url=(
                self.create_url
                or f"https://core.example/subscriptions/synthetic-token-{user_id}"
            ),
            device_limit=kwargs["device_limit"],
        )
        return self.user

    def set_entitlement(self, **kwargs) -> CoreUser:
        self.renewals.append(kwargs)
        self.user = CoreUser(
            subscription_id=kwargs["subscription_id"],
            status="active",
            expires_at=kwargs["expires_at"],
            subscription_url=(
                self.user.subscription_url
                if self.user is not None
                else "https://core.example/subscriptions/stable"
            ),
            device_limit=self.user.device_limit if self.user is not None else 5,
        )
        return self.user

    def suspend_user(self, **kwargs) -> CoreUser:
        self.suspensions.append(kwargs)
        self.user = CoreUser(
            subscription_id=kwargs["subscription_id"],
            status="suspended",
            expires_at=None,
            subscription_url="https://core.example/subscriptions/stable",
            device_limit=self.user.device_limit if self.user is not None else 5,
        )
        return self.user

    def device_usage(self, subscription_ids: list[int]) -> dict[int, dict]:
        return {
            subscription_id: {
                "subscription_id": subscription_id,
                "device_count": 0,
                "device_limit": self.user.device_limit if self.user else 5,
                "device_blocked": False,
            }
            for subscription_id in subscription_ids
        }

    def reset_subscription_devices(self, subscription_id: int) -> dict:
        self.device_resets.append(subscription_id)
        return {
            "subscription_id": subscription_id,
            "device_count": 0,
            "device_limit": 5,
        }

    def create_refresh_job(self, **kwargs) -> dict:
        self.refresh_requests.append(kwargs)
        return {
            "job_id": 7,
            "scope": kwargs["scope"],
            "status": "queued",
            "total": 2,
            "processed": 0,
            "skipped": 0,
        }

    def refresh_job_status(self, job_id: int) -> dict:
        return {
            "job_id": job_id,
            "scope": "admins",
            "status": "complete",
            "total": 2,
            "processed": 2,
            "skipped": 0,
        }

    def close(self) -> None:
        pass


def setup_billing():
    engine = create_engine(
        "sqlite+pysqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    sessions = create_session_factory(engine)
    with sessions() as session:
        seed_plans(session)
    provider = TestProvider("https://billing.example", "synthetic-signing-key")
    return engine, sessions, provider


def test_customer_can_reset_only_own_active_subscription_devices() -> None:
    engine, sessions, _ = setup_billing()
    core = FakeCore()
    with sessions() as session:
        first = Subscription(
            telegram_id=111,
            core_subscription_id=41,
            status="active",
            plan_code="reg_d5_m1",
            device_limit=5,
            issued_by="admin",
            expires_at=now_utc() + timedelta(days=30),
        )
        other = Subscription(
            telegram_id=222,
            core_subscription_id=42,
            status="active",
            plan_code="reg_d5_m1",
            device_limit=5,
            issued_by="admin",
            expires_at=now_utc() + timedelta(days=30),
        )
        expired = Subscription(
            telegram_id=111,
            core_subscription_id=43,
            status="active",
            plan_code="reg_d5_m1",
            device_limit=5,
            issued_by="admin",
            expires_at=now_utc() - timedelta(days=1),
        )
        session.add_all([first, other, expired])
        session.commit()
        first_id, other_id, expired_id = first.id, other.id, expired.id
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
    path = f"/api/v1/customers/111/subscriptions/{first_id}/devices/reset"
    headers = {"X-Service-Key": "service-key"}
    assert client.post(path).status_code == 403
    assert (
        client.post(
            f"/api/v1/customers/111/subscriptions/{other_id}/devices/reset",
            headers=headers,
        ).status_code
        == 404
    )
    assert (
        client.post(
            f"/api/v1/customers/111/subscriptions/{expired_id}/devices/reset",
            headers=headers,
        ).status_code
        == 409
    )
    assert core.device_resets == []
    result = client.post(path, headers=headers)
    assert result.status_code == 200
    assert result.json() == {
        "subscription_id": first_id,
        "device_count": 0,
        "device_limit": 5,
    }
    assert core.device_resets == [41]
    def unavailable(_subscription_id: int) -> dict:
        raise httpx.ConnectError("Core offline")

    core.reset_subscription_devices = unavailable
    assert client.post(path, headers=headers).status_code == 503
    engine.dispose()


def test_seeded_tariffs_have_two_access_tiers_and_exact_discounts() -> None:
    engine, sessions, _ = setup_billing()
    with sessions() as session:
        plans = list(session.scalars(select(Plan).order_by(Plan.sort_order)))
    assert {
        (
            p.code,
            p.access_tier,
            p.duration_days,
            p.price_rubles,
            p.device_limit,
            p.renewal_only,
        )
        for p in plans
        if p.active
    } == {
        (code, tier, days, price, devices, False)
        for code, _, tier, days, price, devices, _ in DEFAULT_PLANS
    } | {
        (code, tier, days, price, devices, True)
        for code, _, tier, days, price, devices in LEGACY_RENEWAL_PLANS
    }
    engine.dispose()


@pytest.mark.parametrize("devices", [2, 5, 10])
def test_new_purchase_snapshots_limit_and_renewal_keeps_it(devices: int) -> None:
    engine, sessions, provider = setup_billing()
    core = FakeCore()
    with sessions() as session:
        service = BillingService(session, provider)
        service.upsert_customer(700 + devices, None, None)
        order = service.create_admin_grant_order(
            700 + devices, f"reg_d{devices}_m1", f"grant-{devices}"
        )
        assert order.device_limit == devices
        subscription_id = order.subscription_id
        assert subscription_id is not None
    assert process_one_job(sessions, core) is True
    assert core.creates[0]["device_limit"] == devices
    with sessions() as session:
        service = BillingService(session, provider)
        subscription = session.get(Subscription, subscription_id)
        assert subscription is not None
        assert subscription.device_limit == devices
        assert subscription.legacy_pricing is False
        plans = service.list_renewal_plans(700 + devices, subscription_id)
        assert [plan["code"] for plan in plans] == [
            f"reg_d{devices}_m{months}" for months in (1, 3, 6)
        ]
        with pytest.raises(BillingError, match="device limit"):
            service.create_admin_renewal_order(
                700 + devices,
                subscription_id,
                "reg_d5_m3" if devices != 5 else "reg_d2_m3",
                f"wrong-limit-{devices}",
            )
        renewal, checkout = service.create_customer_renewal_order(
            700 + devices,
            subscription_id,
            f"reg_d{devices}_m3",
            f"renew-{devices}",
        )
        assert checkout is not None
        assert renewal.device_limit == devices
        assert renewal.amount_rubles == {2: 650, 5: 1190, 10: 1860}[devices]
        service.confirm_test_payment(renewal.id, provider.token(renewal.id))
    assert process_one_job(sessions, core) is True
    assert core.renewals[0]["subscription_id"] == core.user.subscription_id
    engine.dispose()


def test_legacy_pricing_belongs_only_to_original_subscription() -> None:
    engine, sessions, provider = setup_billing()
    core = FakeCore()
    with sessions() as session:
        service = BillingService(session, provider)
        service.upsert_customer(801, None, None)
        first = service.create_admin_grant_order(801, "reg_d5_m1", "first")
        legacy_id = first.subscription_id
    assert process_one_job(sessions, core) is True
    with sessions() as session:
        legacy = session.get(Subscription, legacy_id)
        assert legacy is not None
        legacy.legacy_pricing = True
        legacy.plan_code = "reg_m1"
        session.commit()
        service = BillingService(session, provider)
        assert [
            (p["code"], p["price_rubles"])
            for p in service.list_renewal_plans(801, legacy_id)
        ] == [("reg_m1", 300), ("reg_m3", 810), ("reg_m6", 1440)]
        with pytest.raises(BillingError, match="legacy renewal"):
            service.create_admin_renewal_order(801, legacy_id, "reg_d5_m1", "bad")
        renewed = service.create_admin_renewal_order(
            801, legacy_id, "reg_m3", "legacy-renew"
        )
        assert renewed.amount_rubles == 810
        second = service.create_admin_grant_order(801, "reg_d5_m1", "second")
        new_id = second.subscription_id
    assert process_one_job(sessions, core) is True
    assert process_one_job(sessions, core) is True
    with sessions() as session:
        service = BillingService(session, provider)
        assert session.get(Subscription, legacy_id).legacy_pricing is True
        assert session.get(Subscription, new_id).legacy_pricing is False
        assert service.list_renewal_plans(801, new_id)[0]["price_rubles"] == 450
    engine.dispose()


def test_admin_refresh_endpoints_verify_actor_and_current_admin_list() -> None:
    engine, sessions, _ = setup_billing()
    with sessions() as session:
        session.add_all(
            [
                Customer(telegram_id=111, is_admin=True),
                Customer(telegram_id=222, is_admin=True),
                Customer(telegram_id=333, is_admin=False),
            ]
        )
        session.commit()
    settings = Settings(
        app_env="test",
        database_url="sqlite+pysqlite://",
        public_url="https://billing.example",
        service_api_key="service-key",
        provider="test",
        test_signing_key="synthetic-signing-key",
        core_admin_key="core-key",
    )
    core = FakeCore()
    client = TestClient(create_app(settings, engine=engine, core_client=core))
    headers = {"X-Service-Key": "service-key", "X-Actor-Telegram-Id": "111"}
    denied = client.post(
        "/internal/v1/admin/refresh-jobs",
        headers={"X-Service-Key": "service-key", "X-Actor-Telegram-Id": "333"},
        json={"scope": "admins"},
    )
    admins = client.post(
        "/internal/v1/admin/refresh-jobs", headers=headers, json={"scope": "admins"}
    )
    everyone = client.post(
        "/internal/v1/admin/refresh-jobs", headers=headers, json={"scope": "all"}
    )
    status = client.get("/internal/v1/admin/refresh-jobs/7", headers=headers)
    assert denied.status_code == 403
    assert admins.status_code == everyone.status_code == 202
    assert core.refresh_requests == [
        {
            "scope": "admins",
            "actor_telegram_id": 111,
            "admin_telegram_ids": [111, 222],
        },
        {"scope": "all", "actor_telegram_id": 111, "admin_telegram_ids": []},
    ]
    assert status.json()["processed"] == 2
    engine.dispose()


def test_telegram_identifiers_support_modern_64_bit_values() -> None:
    assert isinstance(Customer.__table__.c.telegram_id.type, BigInteger)
    assert isinstance(Notification.__table__.c.telegram_id.type, BigInteger)
    engine, sessions, _ = setup_billing()
    with sessions() as session:
        service = BillingService(session, TestProvider("https://test", "key"))
        customer = service.upsert_customer(
            7_124_288_048, "public_tester", "Public Tester"
        )
        assert customer.telegram_id == 7_124_288_048
    engine.dispose()


def test_customer_can_have_multiple_access_tiers() -> None:
    engine, sessions, provider = setup_billing()
    with sessions() as session:
        service = BillingService(session, provider)
        service.upsert_customer(123456789, "test", "Test User")
        order, _ = service.create_order(123456789, "std_d5_m1", "switch-tier-1")
        assert order.access_tier == "standard"
    engine.dispose()


def test_payment_is_idempotent_and_provisions_automatically() -> None:
    engine, sessions, provider = setup_billing()
    with sessions() as session:
        service = BillingService(session, provider)
        service.upsert_customer(123456789, "test", "Test User")
        order, checkout = service.create_order(123456789, "reg_d5_m1", "request-0001")
        repeated, repeated_checkout = service.create_order(
            123456789, "reg_d5_m1", "request-0001"
        )
        assert repeated.id == order.id
        assert repeated_checkout == checkout
        service.confirm_test_payment(order.id, provider.token(order.id))
        service.confirm_test_payment(order.id, provider.token(order.id))

    core = FakeCore()
    assert process_one_job(sessions, core) is True
    assert process_one_job(sessions, core) is False
    assert len(core.creates) == 1
    with sessions() as session:
        stored = session.get(Order, order.id)
        customer = session.scalar(
            select(Customer).where(Customer.telegram_id == 123456789)
        )
        notifications = list(session.scalars(select(Notification)))
        assert stored is not None and stored.status == "active"
        subscriptions = list(session.scalars(select(Subscription)))
        assert customer is not None
        assert len(subscriptions) == 1
        assert subscriptions[0].subscription_url is not None
        assert len(notifications) == 1
    engine.dispose()


def test_issue_waits_for_edge_without_repeating_create() -> None:
    engine, sessions, provider = setup_billing()
    with sessions() as session:
        service = BillingService(session, provider)
        service.upsert_customer(123456789, "test", "Test User")
        order = service.create_admin_grant_order(
            123456789, "reg_d5_m1", "wait-edge-001"
        )
    core = FakeCore()
    core.ready = False
    assert process_one_job(sessions, core)
    with sessions() as session:
        assert session.get(Order, order.id).status == "provisioning"
        assert list(session.scalars(select(Notification))) == []
        job = session.get(ProvisionJob, order.id)
        assert job.attempt_count == 0
        job.available_at = now_utc() - timedelta(seconds=1)
        session.commit()
    core.ready = True
    assert process_one_job(sessions, core)
    assert len(core.creates) == 1
    with sessions() as session:
        assert session.get(Order, order.id).status == "active"
        assert len(list(session.scalars(select(Notification)))) == 1
    engine.dispose()


def test_admin_renewal_preserves_subscription_and_accumulates_time() -> None:
    engine, sessions, provider = setup_billing()
    core = FakeCore()
    with sessions() as session:
        service = BillingService(session, provider)
        customer = service.upsert_customer(123456789, "test", "Test User")
        issued = service.create_admin_grant_order(
            customer.telegram_id, "reg_d5_m1", "admin-issue-0001"
        )
    assert process_one_job(sessions, core) is True

    with sessions() as session:
        subscription = session.get(Subscription, issued.subscription_id)
        assert subscription is not None
        original_id = subscription.id
        original_url = subscription.subscription_url
        original_expiry = subscription.expires_at
        service = BillingService(session, provider)
        first = service.create_admin_renewal_order(
            customer.telegram_id,
            subscription.id,
            "reg_d5_m3",
            "admin-renew-0001",
        )
        repeated = service.create_admin_renewal_order(
            customer.telegram_id,
            subscription.id,
            "reg_d5_m3",
            "admin-renew-0001",
        )
        second = service.create_admin_renewal_order(
            customer.telegram_id,
            subscription.id,
            "reg_d5_m6",
            "admin-renew-0002",
        )
        assert repeated.id == first.id
        assert first.target_expires_at.replace(tzinfo=None) == (
            original_expiry + timedelta(days=90)
        )
        assert second.target_expires_at.replace(tzinfo=None) == (
            first.target_expires_at.replace(tzinfo=None) + timedelta(days=180)
        )
        first_job = session.get(ProvisionJob, first.id)
        assert first_job is not None
        first_job.available_at = now_utc() + timedelta(hours=1)
        session.commit()

    assert process_one_job(sessions, core) is True
    with sessions() as session:
        first_job = session.get(ProvisionJob, first.id)
        assert first_job is not None
        first_job.available_at = now_utc()
        session.commit()
    assert process_one_job(sessions, core) is True
    assert process_one_job(sessions, core) is False
    assert len(core.creates) == 1
    assert len(core.renewals) == 2
    with sessions() as session:
        subscriptions = list(session.scalars(select(Subscription)))
        assert len(subscriptions) == 1
        assert subscriptions[0].id == original_id
        assert subscriptions[0].subscription_url == original_url
        assert subscriptions[0].expires_at == second.target_expires_at.replace(
            tzinfo=None
        )
        assert subscriptions[0].plan_code == "reg_d5_m6"
    engine.dispose()


def test_expiry_reminders_are_scheduled_once_for_each_future_threshold() -> None:
    engine, sessions, provider = setup_billing()
    moment = now_utc()
    expiry = moment + timedelta(days=2)
    with sessions() as session:
        service = BillingService(session, provider)
        customer = service.upsert_customer(123456789, "test", "Test User")
        session.add(
            Subscription(
                telegram_id=customer.telegram_id,
                status="active",
                plan_code="std_d5_m1",
                subscription_url="https://core.example/subscriptions/stable",
                expires_at=expiry,
                issued_by="test",
            )
        )
        session.commit()

    assert schedule_expiry_reminders(sessions, now=moment) == 3
    assert schedule_expiry_reminders(sessions, now=moment) == 0
    with sessions() as session:
        reminders = list(
            session.scalars(select(Notification).order_by(Notification.available_at))
        )
        assert [item.kind for item in reminders] == [
            "subscription.expiring.24h",
            "subscription.expiring.6h",
            "subscription.expiring.1h",
        ]
        scheduled_at = [
            item.available_at.replace(tzinfo=expiry.tzinfo) for item in reminders
        ]
        assert scheduled_at == [
            expiry - timedelta(hours=24),
            expiry - timedelta(hours=6),
            expiry - timedelta(hours=1),
        ]
        assert all(item.status == "pending" for item in reminders)
    engine.dispose()


def test_expiry_reminders_do_not_backfill_missed_thresholds() -> None:
    engine, sessions, provider = setup_billing()
    moment = now_utc()
    with sessions() as session:
        service = BillingService(session, provider)
        customer = service.upsert_customer(123456789, "test", "Test User")
        session.add(
            Subscription(
                telegram_id=customer.telegram_id,
                status="active",
                plan_code="std_d5_m1",
                subscription_url="https://core.example/subscriptions/stable",
                expires_at=moment + timedelta(hours=5),
                issued_by="test",
            )
        )
        session.commit()

    assert schedule_expiry_reminders(sessions, now=moment) == 1
    with sessions() as session:
        reminder = session.scalar(select(Notification))
        assert reminder is not None
        assert reminder.kind == "subscription.expiring.1h"
    engine.dispose()


def test_each_paid_order_creates_independent_subscription() -> None:
    engine, sessions, provider = setup_billing()
    with sessions() as session:
        service = BillingService(session, provider)
        service.upsert_customer(123456789, "test", "Test User")
        orders = []
        for index, plan_code in enumerate(
            ("reg_d5_m1", "reg_d5_m3", "reg_d5_m6"), start=1
        ):
            order, _ = service.create_order(123456789, plan_code, f"cumulative-{index}")
            service.confirm_test_payment(order.id, provider.token(order.id))
            orders.append(order)

        targets = [order.target_expires_at for order in orders]
        assert all(target is not None for target in targets)
        durations = [30, 90, 180]
        for target, duration in zip(targets, durations, strict=True):
            remaining = target - now_utc()  # type: ignore[operator]
            assert timedelta(days=duration, seconds=-5) < remaining
            assert remaining <= timedelta(days=duration)

    core = FakeCore()
    assert process_one_job(sessions, core) is True
    assert process_one_job(sessions, core) is True
    assert process_one_job(sessions, core) is True
    assert process_one_job(sessions, core) is False
    with sessions() as session:
        customer = session.scalar(
            select(Customer).where(Customer.telegram_id == 123456789)
        )
        assert customer is not None
        subscriptions = list(
            session.scalars(select(Subscription).order_by(Subscription.id))
        )
        assert len(subscriptions) == 3
        assert len(core.creates) == 3
        assert core.renewals == []
        assert len({item.core_subscription_id for item in subscriptions}) == 3
        assert len({item.subscription_url for item in subscriptions}) == 3
        for subscription, target in zip(subscriptions, targets, strict=True):
            assert subscription.expires_at is not None
            assert subscription.expires_at.replace(tzinfo=target.tzinfo) == target
    engine.dispose()


def test_new_order_does_not_extend_existing_entitlement() -> None:
    engine, sessions, provider = setup_billing()
    current_expiry = now_utc() + timedelta(days=180)
    with sessions() as session:
        service = BillingService(session, provider)
        customer = service.upsert_customer(123456789, "test", "Test User")
        session.add(
            Subscription(
                telegram_id=customer.telegram_id,
                status="active",
                plan_code="reg_d5_m1",
                subscription_url="https://core.example/subscriptions/stable",
                expires_at=current_expiry,
                issued_by="admin",
            )
        )
        session.commit()
        order, _ = service.create_order(123456789, "reg_d5_m1", "older-retry")
        service.confirm_test_payment(order.id, provider.token(order.id))
        order.target_expires_at = now_utc() + timedelta(days=30)
        session.commit()

    core = FakeCore()
    assert process_one_job(sessions, core) is True
    assert len(core.creates) == 1
    assert core.renewals == []
    with sessions() as session:
        stored = session.get(Order, order.id)
        customer = session.scalar(
            select(Customer).where(Customer.telegram_id == 123456789)
        )
        assert stored is not None
        assert customer is not None
        subscriptions = list(
            session.scalars(select(Subscription).order_by(Subscription.id))
        )
        assert len(subscriptions) == 2
        assert subscriptions[0].subscription_url == (
            "https://core.example/subscriptions/stable"
        )
        assert subscriptions[1].subscription_url != subscriptions[0].subscription_url
        assert stored.target_expires_at is not None
        assert stored.target_expires_at.replace(tzinfo=current_expiry.tzinfo) < (
            current_expiry
        )
    engine.dispose()


def test_provisioning_retries_without_losing_paid_order() -> None:
    engine, sessions, provider = setup_billing()
    with sessions() as session:
        service = BillingService(session, provider)
        service.upsert_customer(123, None, "Retry User")
        order, _ = service.create_order(123, "reg_d5_m3", "request-retry")
        service.confirm_test_payment(order.id, provider.token(order.id))
    core = FakeCore(failures=1)
    assert process_one_job(sessions, core) is True
    with sessions() as session:
        job = session.get(ProvisionJob, order.id)
        assert job is not None and job.status == "retry_wait"
        job.available_at = now_utc() - timedelta(seconds=1)
        session.commit()
    assert process_one_job(sessions, core) is True
    assert len(core.creates) == 1
    with sessions() as session:
        assert session.get(Order, order.id).status == "active"  # type: ignore[union-attr]
    engine.dispose()


def test_redacted_core_url_is_never_sent_as_subscription() -> None:
    engine, sessions, provider = setup_billing()
    with sessions() as session:
        service = BillingService(session, provider)
        customer = service.upsert_customer(123, None, "Broken URL User")
        session.add(
            Subscription(
                telegram_id=customer.telegram_id,
                status="active",
                plan_code="reg_d5_m1",
                subscription_url="https://core.example/subscriptions/<stable-token-redacted>",
                expires_at=now_utc() + timedelta(days=30),
                issued_by="admin",
            )
        )
        order, _ = service.create_order(123, "reg_d5_m1", "redacted-url-retry")
        service.confirm_test_payment(order.id, provider.token(order.id))

    core = FakeCore()
    core.create_url = "https://core.example/subscriptions/<stable-token-redacted>"
    assert process_one_job(sessions, core) is True
    with sessions() as session:
        stored = session.get(Order, order.id)
        job = session.get(ProvisionJob, order.id)
        assert stored is not None and stored.status == "retry_wait"
        assert job is not None and job.status == "retry_wait"
        assert list(session.scalars(select(Notification))) == []
    engine.dispose()


def test_redacted_core_url_does_not_reuse_another_subscription() -> None:
    engine, sessions, provider = setup_billing()
    stable_url = "https://core.example/subscriptions/stable"
    with sessions() as session:
        service = BillingService(session, provider)
        customer = service.upsert_customer(123, None, "Renewing User")
        session.add(
            Subscription(
                telegram_id=customer.telegram_id,
                status="active",
                plan_code="reg_d5_m1",
                subscription_url=stable_url,
                expires_at=now_utc() + timedelta(days=30),
                issued_by="admin",
            )
        )
        session.commit()
        order, _ = service.create_order(123, "reg_d5_m1", "redacted-url-renewal")
        service.confirm_test_payment(order.id, provider.token(order.id))

    core = FakeCore()
    core.create_url = "https://core.example/subscriptions/<stable-token-redacted>"
    assert process_one_job(sessions, core) is True
    with sessions() as session:
        stored = session.get(Order, order.id)
        subscriptions = list(
            session.scalars(select(Subscription).order_by(Subscription.id))
        )
        assert stored is not None and stored.status == "retry_wait"
        assert subscriptions[-1].status == "pending"
        assert subscriptions[-1].subscription_url is None
    engine.dispose()


def test_repair_redacted_subscription_recovers_original_core_token() -> None:
    engine, sessions, provider = setup_billing()
    with sessions() as session:
        service = BillingService(session, provider)
        service.upsert_customer(123, None, "Repair User")
        order, _ = service.create_order(123, "reg_d5_m1", "repair-redacted-url")
        service.confirm_test_payment(order.id, provider.token(order.id))
        subscription = session.get(Subscription, order.subscription_id)
        assert subscription is not None
        subscription.subscription_url = (
            "https://core.example/subscriptions/<stable-token-redacted>"
        )
        session.commit()

    core = FakeCore()
    assert repair_redacted_subscriptions(sessions, core) == 1
    with sessions() as session:
        subscription = session.get(Subscription, order.subscription_id)
        assert subscription is not None
        assert "<stable-token-redacted>" not in subscription.subscription_url
        assert subscription.core_subscription_id == 1
    engine.dispose()


def test_worker_resumes_job_left_provisioning_by_restart() -> None:
    engine, sessions, provider = setup_billing()
    with sessions() as session:
        service = BillingService(session, provider)
        service.upsert_customer(456, None, "Restart User")
        order, _ = service.create_order(456, "reg_d5_m1", "request-restart")
        service.confirm_test_payment(order.id, provider.token(order.id))
        job = session.get(ProvisionJob, order.id)
        assert job is not None
        job.status = "provisioning"
        session.commit()
    core = FakeCore()
    assert process_one_job(sessions, core) is True
    assert len(core.creates) == 1
    engine.dispose()


def test_bad_test_payment_signature_does_not_mark_paid() -> None:
    engine, sessions, provider = setup_billing()
    with sessions() as session:
        service = BillingService(session, provider)
        service.upsert_customer(123, None, None)
        order, _ = service.create_order(123, "reg_d5_m1", "request-bad-signature")
        try:
            service.confirm_test_payment(order.id, "bad")
        except Exception as exc:
            assert "signature" in str(exc)
        assert session.get(Order, order.id).status == "pending"  # type: ignore[union-attr]
    engine.dispose()


def test_checkout_confirmation_preserves_public_url_prefix() -> None:
    engine, _, provider = setup_billing()
    settings = Settings(
        app_env="test",
        database_url="sqlite+pysqlite://",
        public_url="https://core.example/billing",
        service_api_key="service-key",
        provider="test",
        test_signing_key="synthetic-signing-key",
        test_payer_ids=[123456789],
        core_admin_key="core-key",
    )
    order_id = 123
    app = create_app(settings, engine=engine, core_client=FakeCore())
    response = TestClient(app).get(
        f"/test-pay/{order_id}", params={"token": provider.token(order_id)}
    )
    assert response.status_code == 200
    assert (
        f'action="https://core.example/billing/test-pay/{order_id}/confirm?token='
        in response.text
    )
    engine.dispose()


def test_test_checkout_is_available_only_to_allowlisted_telegram_id() -> None:
    engine, _, _ = setup_billing()
    settings = Settings(
        app_env="test",
        database_url="sqlite+pysqlite://",
        public_url="https://core.example/billing",
        service_api_key="service-key",
        provider="test",
        test_signing_key="synthetic-signing-key",
        test_payer_ids=[123456789],
        core_admin_key="core-key",
    )
    client = TestClient(create_app(settings, engine=engine, core_client=FakeCore()))
    headers = {"X-Service-Key": "service-key"}

    for telegram_id in (123456789, 111222333):
        response = client.post(
            "/api/v1/customers",
            headers=headers,
            json={"telegram_id": telegram_id},
        )
        assert response.status_code == 200

    denied = client.post(
        "/api/v1/orders",
        headers=headers,
        json={
            "telegram_id": 111222333,
            "plan_code": "reg_d5_m1",
            "idempotency_key": "public-user-order",
        },
    )
    assert denied.status_code == 403

    created = client.post(
        "/api/v1/orders",
        headers=headers,
        json={
            "telegram_id": 123456789,
            "plan_code": "reg_d5_m1",
            "idempotency_key": "admin-test-order",
        },
    )
    assert created.status_code == 200
    order_id = created.json()["order_id"]

    mismatch = client.post(
        f"/internal/v1/test-payments/{order_id}/confirm",
        headers=headers,
        json={"telegram_id": 111222333},
    )
    assert mismatch.status_code == 403
    confirmed = client.post(
        f"/internal/v1/test-payments/{order_id}/confirm",
        headers=headers,
        json={"telegram_id": 123456789},
    )
    assert confirmed.status_code == 200
    assert confirmed.json()["status"] == "paid"
    engine.dispose()


def test_admin_panel_uses_billing_and_core_pipeline() -> None:
    engine, sessions, _ = setup_billing()
    settings = Settings(
        app_env="test",
        database_url="sqlite+pysqlite://",
        public_url="https://core.example/billing",
        service_api_key="service-key",
        provider="test",
        test_signing_key="synthetic-signing-key",
        test_payer_ids=[],
        core_admin_key="core-key",
    )
    core = FakeCore()
    client = TestClient(create_app(settings, engine=engine, core_client=core))
    headers = {
        "X-Service-Key": "service-key",
        "X-Actor-Telegram-Id": "7500000001",
    }
    registered = client.post(
        "/api/v1/customers",
        headers=headers,
        json={
            "telegram_id": 7_500_000_001,
            "username": "@Public_Tester",
            "full_name": "Public Tester",
        },
    )
    assert registered.status_code == 200
    assert (
        client.get(
            "/internal/v1/admin/stats", headers={"X-Service-Key": "service-key"}
        ).status_code
        == 403
    )
    assert client.get("/internal/v1/admin/stats", headers=headers).status_code == 403
    with sessions() as session:
        actor = session.scalar(
            select(Customer).where(Customer.telegram_id == 7_500_000_001)
        )
        assert actor is not None
        actor.is_admin = True
        session.commit()
    mismatch = client.post(
        "/internal/v1/admin/grants",
        headers=headers,
        json={
            "actor_telegram_id": 123_456_789,
            "telegram_id": 7_500_000_001,
            "plan_code": "reg_d5_m1",
            "idempotency_key": "spoofed-actor",
        },
    )
    assert mismatch.status_code == 403

    grant = client.post(
        "/internal/v1/admin/grants",
        headers=headers,
        json={
            "actor_telegram_id": 7_500_000_001,
            "telegram_id": 7_500_000_001,
            "plan_code": "reg_d5_m1",
            "idempotency_key": "admin-panel-grant-1",
        },
    )
    assert grant.status_code == 200
    repeated_grant = client.post(
        "/internal/v1/admin/grants",
        headers=headers,
        json={
            "actor_telegram_id": 7_500_000_001,
            "telegram_id": 7_500_000_001,
            "plan_code": "reg_d5_m1",
            "idempotency_key": "admin-panel-grant-1",
        },
    )
    assert repeated_grant.status_code == 200
    assert repeated_grant.json()["order_id"] == grant.json()["order_id"]
    assert process_one_job(sessions, core) is True
    assert process_one_job(sessions, core) is False

    stats = client.get("/internal/v1/admin/stats", headers=headers)
    assert stats.status_code == 200
    assert stats.json() == {
        "customers": 1,
        "active_entitlements": 1,
        "provisioning": 0,
        "retry_wait": 0,
    }
    found = client.get(
        "/internal/v1/admin/customers",
        headers=headers,
        params={"query": "@public_tester"},
    )
    assert found.status_code == 200
    assert found.json()["telegram_id"] == 7_500_000_001
    assert found.json()["subscription_url"].startswith(
        "https://core.example/subscriptions/"
    )
    original_url = found.json()["subscription_url"]
    subscription_id = found.json()["subscriptions"][0]["subscription_id"]
    renewal = client.post(
        "/internal/v1/admin/renewals",
        headers=headers,
        json={
            "actor_telegram_id": 7_500_000_001,
            "telegram_id": 7_500_000_001,
            "subscription_id": subscription_id,
            "plan_code": "reg_d5_m3",
            "idempotency_key": "admin-panel-renew-1",
        },
    )
    assert renewal.status_code == 200
    assert renewal.json()["operation"] == "renew"
    assert process_one_job(sessions, core) is True
    assert len(core.creates) == 1
    assert len(core.renewals) == 1
    after_renewal = client.get(
        "/internal/v1/admin/customers",
        headers=headers,
        params={"query": "7500000001"},
    )
    assert after_renewal.json()["subscription_url"] == original_url

    suspended = client.post(
        "/internal/v1/admin/customers/7500000001/suspend",
        headers=headers,
        json={"actor_telegram_id": 7_500_000_001},
    )
    assert suspended.status_code == 200
    assert suspended.json()["entitlement_status"] == "suspended"
    assert len(core.suspensions) == 1

    public_customer = client.get("/api/v1/customers/7500000001", headers=headers)
    assert public_customer.status_code == 200
    assert public_customer.json()["is_admin"] is True
    assert public_customer.json()["entitlement_status"] == "suspended"
    assert public_customer.json()["entitlement_expires_at"] is not None
    assert public_customer.json()["access_tier"] == "regions"
    assert public_customer.json()["has_subscription"] is True
    assert public_customer.json()["subscription_url"].startswith(
        "https://core.example/subscriptions/"
    )

    public_subscriptions = client.get(
        "/api/v1/customers/7500000001/subscriptions", headers=headers
    )
    assert public_subscriptions.status_code == 200
    assert public_subscriptions.json()[0]["status"] == "suspended"
    assert public_subscriptions.json()[0]["device_limit"] == 5

    renewed = client.post(
        "/internal/v1/admin/grants",
        headers=headers,
        json={
            "actor_telegram_id": 7_500_000_001,
            "telegram_id": 7_500_000_001,
            "plan_code": "reg_d5_m3",
            "idempotency_key": "admin-panel-grant-2",
        },
    )
    assert renewed.status_code == 200
    assert process_one_job(sessions, core) is True
    assert len(core.creates) == 2
    assert len(core.renewals) == 1
    restored = client.get(
        "/internal/v1/admin/customers",
        headers=headers,
        params={"query": "7500000001"},
    )
    assert restored.status_code == 200
    assert restored.json()["entitlement_status"] == "active"
    engine.dispose()


def test_admin_grant_creates_unknown_numeric_customer_automatically() -> None:
    engine, sessions, _ = setup_billing()
    settings = Settings(
        app_env="test",
        database_url="sqlite+pysqlite://",
        public_url="https://core.example/billing",
        service_api_key="service-key",
        provider="test",
        test_signing_key="synthetic-signing-key",
        test_payer_ids=[],
        core_admin_key="core-key",
    )
    core = FakeCore()
    client = TestClient(create_app(settings, engine=engine, core_client=core))
    with sessions() as session:
        session.add(
            Customer(
                telegram_id=123_456_789,
                username="admin",
                full_name="Admin",
                is_admin=True,
            )
        )
        session.commit()
    headers = {
        "X-Service-Key": "service-key",
        "X-Actor-Telegram-Id": "123456789",
    }

    grant = client.post(
        "/internal/v1/admin/grants",
        headers=headers,
        json={
            "actor_telegram_id": 123_456_789,
            "telegram_id": 7_500_000_002,
            "plan_code": "reg_d5_m1",
            "idempotency_key": "admin-new-customer-1",
        },
    )
    assert grant.status_code == 200
    assert grant.json()["status"] == "paid"
    assert process_one_job(sessions, core) is True

    found = client.get(
        "/internal/v1/admin/customers",
        headers=headers,
        params={"query": "7500000002"},
    )
    assert found.status_code == 200
    assert found.json()["entitlement_status"] == "active"
    assert found.json()["has_subscription"] is True
    assert len(core.creates) == 1
    engine.dispose()


def test_discount_promo_admin_api_and_checkout_price() -> None:
    engine, sessions, _ = setup_billing()
    settings = Settings(
        app_env="test",
        database_url="sqlite+pysqlite://",
        public_url="https://core.example/billing",
        service_api_key="service-key",
        provider="test",
        test_signing_key="synthetic-signing-key",
        test_payer_ids=[222_222_222],
        core_admin_key="core-key",
    )
    client = TestClient(create_app(settings, engine=engine, core_client=FakeCore()))
    with sessions() as session:
        session.add_all(
            [
                Customer(
                    telegram_id=111_111_111,
                    username="admin",
                    full_name="Admin",
                    is_admin=True,
                ),
                Customer(
                    telegram_id=222_222_222,
                    username="buyer",
                    full_name="Buyer",
                ),
            ]
        )
        session.commit()
    service_headers = {"X-Service-Key": "service-key"}
    admin_headers = {
        **service_headers,
        "X-Actor-Telegram-Id": "111111111",
    }

    denied = client.post(
        "/internal/v1/admin/discount-promos",
        headers=service_headers,
        json={
            "code": "API25",
            "discount_percent": 25,
            "duration_hours": 0,
            "max_redemptions": 5,
        },
    )
    assert denied.status_code == 403
    created = client.post(
        "/internal/v1/admin/discount-promos",
        headers=admin_headers,
        json={
            "code": "API25",
            "discount_percent": 25,
            "duration_hours": 0,
            "max_redemptions": 5,
        },
    )
    assert created.status_code == 200
    assert created.json()["duration_hours"] == 0
    assert created.json()["valid_until"] is None
    promo_id = created.json()["promo_id"]
    updated = client.patch(
        f"/internal/v1/admin/discount-promos/{promo_id}",
        headers=admin_headers,
        json={"duration_hours": 48, "max_redemptions": 10},
    )
    assert updated.status_code == 200
    assert updated.json()["duration_hours"] == 48
    assert updated.json()["max_redemptions"] == 10

    applied = client.post(
        "/api/v1/promos",
        headers=service_headers,
        json={"telegram_id": 222_222_222, "promo_code": "api25"},
    )
    assert applied.status_code == 200
    assert applied.json()["discount"]["discount_percent"] == 25
    order = client.post(
        "/api/v1/orders",
        headers=service_headers,
        json={
            "telegram_id": 222_222_222,
            "plan_code": "reg_d5_m1",
            "idempotency_key": "api-discount-order",
        },
    )
    assert order.status_code == 200
    assert order.json()["base_amount_rubles"] == 450
    assert order.json()["discount_amount_rubles"] == 113
    assert order.json()["amount_rubles"] == 337
    assert order.json()["discount_promo_code"] == "API25"
    engine.dispose()


def test_admin_partner_delete_endpoint_preserves_referred_history() -> None:
    engine, sessions, _ = setup_billing()
    settings = Settings(
        app_env="test",
        database_url="sqlite+pysqlite://",
        public_url="https://core.example/billing",
        service_api_key="service-key",
        provider="test",
        test_signing_key="synthetic-signing-key",
        test_payer_ids=[],
        core_admin_key="core-key",
    )
    client = TestClient(create_app(settings, engine=engine, core_client=FakeCore()))
    with sessions() as session:
        session.add(
            Customer(
                telegram_id=111_111_111,
                username="admin",
                full_name="Admin",
                is_admin=True,
            )
        )
        session.commit()
    headers = {
        "X-Service-Key": "service-key",
        "X-Actor-Telegram-Id": "111111111",
    }
    created = client.post(
        "/internal/v1/admin/partners",
        headers=headers,
        json={
            "telegram_id": 222_222_222,
            "name": "Partner",
            "ref_code": "partner",
            "promo_code": "PARTNER",
        },
    )
    assert created.status_code == 200
    deleted = client.delete(
        "/internal/v1/admin/partners/partner",
        headers=headers,
    )
    assert deleted.status_code == 200
    assert deleted.json() == {"status": "deleted", "ref_code": "partner"}

    client.post(
        "/internal/v1/admin/partners",
        headers=headers,
        json={
            "telegram_id": 222_222_222,
            "name": "Partner",
            "ref_code": "partner",
            "promo_code": "PARTNER",
        },
    )
    client.post(
        "/api/v1/customers",
        headers={"X-Service-Key": "service-key"},
        json={
            "telegram_id": 333_333_333,
            "username": "referred",
            "full_name": "Referred",
            "ref_code": "partner",
        },
    )
    blocked = client.delete(
        "/internal/v1/admin/partners/partner",
        headers=headers,
    )
    assert blocked.status_code == 409
    assert "disable it instead" in blocked.json()["detail"]
    engine.dispose()


def test_expired_subscription_is_derived_from_expiry_time_in_api() -> None:
    engine, sessions, _ = setup_billing()
    settings = Settings(
        app_env="test",
        database_url="sqlite+pysqlite://",
        public_url="https://core.example/billing",
        service_api_key="service-key",
        provider="test",
        test_signing_key="synthetic-signing-key",
        test_payer_ids=[],
        core_admin_key="core-key",
    )
    with sessions() as session:
        customer = Customer(
            telegram_id=444_444_444,
            username="expired",
            full_name="Expired User",
        )
        session.add(customer)
        session.add(
            Subscription(
                telegram_id=customer.telegram_id,
                status="active",
                plan_code="reg_d5_m1",
                subscription_url="https://core.example/subscriptions/expired",
                expires_at=now_utc() - timedelta(minutes=1),
                issued_by="test",
            )
        )
        session.commit()
    client = TestClient(create_app(settings, engine=engine, core_client=FakeCore()))
    headers = {"X-Service-Key": "service-key"}

    customer_response = client.get(
        "/api/v1/customers/444444444",
        headers=headers,
    )
    subscriptions_response = client.get(
        "/api/v1/customers/444444444/subscriptions",
        headers=headers,
    )

    assert customer_response.status_code == 200
    assert customer_response.json()["entitlement_status"] == "expired"
    assert subscriptions_response.status_code == 200
    assert subscriptions_response.json()[0]["status"] == "expired"

    assert expire_subscriptions(sessions) == 1
    assert expire_subscriptions(sessions) == 0
    with sessions() as session:
        stored = session.scalar(
            select(Subscription).where(Subscription.telegram_id == 444_444_444)
        )
        assert stored is not None and stored.status == "expired"
    engine.dispose()

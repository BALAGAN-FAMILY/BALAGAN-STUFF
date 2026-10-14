from datetime import UTC, datetime

from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.pool import StaticPool

from billing.app import create_app
from billing.config import Settings
from billing.database import Base, create_session_factory
from billing.device_overages import schedule_device_overage_alerts
from billing.models import Customer, Notification, now_utc


class FakeCore:
    def __init__(self) -> None:
        self.violations: list[dict] = []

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
        session.add_all(
            [
                Customer(telegram_id=101, username="customer"),
                Customer(telegram_id=202, is_admin=True),
            ]
        )
        session.commit()
    return engine, sessions


def test_overage_alerts_are_deduplicated_by_moscow_day() -> None:
    engine, sessions = setup_state()
    core = FakeCore()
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


def test_overage_admin_api_requires_current_admin() -> None:
    engine, _sessions = setup_state()
    core = FakeCore()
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
    path = "/internal/v1/admin/device-overages"
    ordinary = {"X-Service-Key": "service-key", "X-Actor-Telegram-Id": "101"}
    admin = {"X-Service-Key": "service-key", "X-Actor-Telegram-Id": "202"}
    assert client.get(path, headers=ordinary).status_code == 403
    overages = client.get(path, headers=admin)
    assert overages.status_code == 200
    assert overages.json()[0]["username"] == "customer"
    engine.dispose()

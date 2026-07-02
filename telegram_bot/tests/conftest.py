"""Общие фикстуры для тестов бота."""
import pytest
from unittest.mock import AsyncMock, MagicMock

from app.backend_client import BackendClient, Plan, Subscription, User, Stats
from datetime import datetime, timezone


def _make_user(**kwargs) -> User:
    defaults = dict(
        id="00000000-0000-0000-0000-000000000001",
        telegram_id=123456789,
        username="testuser",
        full_name="Test User",
        is_banned=False,
        created_at=datetime(2026, 1, 1, tzinfo=timezone.utc),
        updated_at=datetime(2026, 1, 1, tzinfo=timezone.utc),
    )
    return User(**{**defaults, **kwargs})


def _make_plan(**kwargs) -> Plan:
    defaults = dict(
        id="00000000-0000-0000-0000-000000000010",
        code="m1",
        display_name="1 месяц",
        duration_days=30,
        price_kopecks=20000,
        sort_order=1,
    )
    return Plan(**{**defaults, **kwargs})


def _make_subscription(**kwargs) -> Subscription:
    defaults = dict(
        id="00000000-0000-0000-0000-000000000020",
        user_id="00000000-0000-0000-0000-000000000001",
        status="active",
        started_at=datetime(2026, 6, 1, tzinfo=timezone.utc),
        expires_at=datetime(2026, 12, 1, tzinfo=timezone.utc),
    )
    return Subscription(**{**defaults, **kwargs})


@pytest.fixture
def user():
    return _make_user()


@pytest.fixture
def plan():
    return _make_plan()


@pytest.fixture
def subscription():
    return _make_subscription()


@pytest.fixture
def mock_backend(user, plan, subscription):
    backend = AsyncMock(spec=BackendClient)
    backend.upsert_user.return_value = user
    backend.get_user.return_value = user
    backend.list_plans.return_value = [plan]
    backend.get_subscription.return_value = subscription
    backend.initiate_payment.return_value = {
        "payment_url": "https://auth.robokassa.ru/Merchant/Index/test",
        "payment_id": "00000000-0000-0000-0000-000000000030",
        "inv_id": 42,
    }
    backend.get_token.return_value = "test-token-abc123"
    backend.reissue_token.return_value = "new-token-xyz789"
    backend.admin_get_stats.return_value = Stats(user_count=10, active_subscription_count=7)
    backend.admin_grant_subscription.return_value = subscription
    backend.admin_ban_user.return_value = None
    backend.admin_unban_user.return_value = None
    return backend

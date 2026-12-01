"""Unit-тесты BackendClient (respx mock)."""
from datetime import datetime, timedelta, timezone

import pytest
import respx
from httpx import Response

from app.backend_client import (
    BackendClient,
    BackendError,
    BackendUnavailableError,
    Plan,
    Subscription,
    User,
)


@pytest.fixture
def client():
    return BackendClient(base_url="http://backend.test", admin_api_key="test-key")


@pytest.fixture(autouse=True)
async def respx_ctx():
    async with respx.mock(base_url="http://backend.test", assert_all_called=False) as mock:
        yield mock


async def test_upsert_user_returns_user(client: BackendClient, respx_ctx):
    payload = {
        "id": "aaaa-0000",
        "telegram_id": 123,
        "username": "usr",
        "full_name": "Test",
        "is_banned": False,
        "created_at": "2026-01-01T00:00:00+00:00",
        "updated_at": "2026-01-01T00:00:00+00:00",
    }
    respx_ctx.post("/api/v1/users").mock(return_value=Response(201, json=payload))
    user = await client.upsert_user(123, "usr", "Test")
    assert isinstance(user, User)
    assert user.telegram_id == 123


async def test_upsert_user_backend_unavailable(client: BackendClient, respx_ctx):
    import httpx
    respx_ctx.post("/api/v1/users").mock(side_effect=httpx.ConnectError("refused"))
    with pytest.raises(BackendUnavailableError):
        await client.upsert_user(123, None, None)


async def test_list_plans_parses_list(client: BackendClient, respx_ctx):
    payload = [{
        "id": "bbbb-0000",
        "code": "m1",
        "display_name": "1 месяц",
        "duration_days": 30,
        "price_kopecks": 20000,
        "sort_order": 1,
    }]
    respx_ctx.get("/api/v1/plans").mock(return_value=Response(200, json=payload))
    plans = await client.list_plans()
    assert len(plans) == 1
    assert isinstance(plans[0], Plan)
    assert plans[0].price_rubles == 200


async def test_get_subscription_returns_none_on_404(client: BackendClient, respx_ctx):
    respx_ctx.get("/api/v1/users/999/subscription").mock(return_value=Response(404))
    result = await client.get_subscription(999)
    assert result is None


async def test_get_subscription_returns_subscription(client: BackendClient, respx_ctx):
    expires_at = datetime.now(timezone.utc) + timedelta(days=30)
    payload = {
        "id": "cccc-0000",
        "user_id": "aaaa-0000",
        "status": "active",
        "started_at": "2026-01-01T00:00:00+00:00",
        "expires_at": expires_at.isoformat(),
    }
    respx_ctx.get("/api/v1/users/123/subscription").mock(return_value=Response(200, json=payload))
    sub = await client.get_subscription(123)
    assert sub is not None
    assert sub.is_active is True
    assert sub.days_left is not None and sub.days_left > 0


async def test_get_token(client: BackendClient, respx_ctx):
    respx_ctx.get("/api/v1/users/123/token").mock(return_value=Response(200, json={"token": "mytoken"}))
    token = await client.get_token(123)
    assert token == "mytoken"


async def test_reissue_token(client: BackendClient, respx_ctx):
    respx_ctx.post("/api/v1/users/123/token/reissue").mock(return_value=Response(200, json={"token": "newtoken"}))
    token = await client.reissue_token(123)
    assert token == "newtoken"


async def test_initiate_payment(client: BackendClient, respx_ctx):
    payload = {"payment_url": "https://robokassa.ru/pay", "payment_id": "xxx", "inv_id": 1}
    respx_ctx.post("/api/v1/payments/initiate").mock(return_value=Response(201, json=payload))
    result = await client.initiate_payment(123, "m1")
    assert "payment_url" in result


async def test_admin_get_stats(client: BackendClient, respx_ctx):
    respx_ctx.get("/api/v1/admin/stats").mock(
        return_value=Response(200, json={"user_count": 5, "active_subscription_count": 3})
    )
    stats = await client.admin_get_stats()
    assert stats.user_count == 5
    assert stats.active_subscription_count == 3


async def test_admin_get_stats_forbidden_raises(client: BackendClient, respx_ctx):
    respx_ctx.get("/api/v1/admin/stats").mock(return_value=Response(403))
    with pytest.raises(BackendError) as exc_info:
        await client.admin_get_stats()
    assert exc_info.value.status_code == 403


async def test_admin_grant_subscription(client: BackendClient, respx_ctx):
    payload = {
        "id": "s1",
        "user_id": "u1",
        "status": "active",
        "started_at": "2026-01-01T00:00:00+00:00",
        "expires_at": "2026-12-01T00:00:00+00:00",
    }
    respx_ctx.post("/api/v1/admin/subscriptions/grant").mock(return_value=Response(201, json=payload))
    sub = await client.admin_grant_subscription(123, 30)
    assert isinstance(sub, Subscription)
    assert sub.is_active


async def test_admin_ban_user(client: BackendClient, respx_ctx):
    respx_ctx.post("/api/v1/admin/users/ban").mock(return_value=Response(204))
    await client.admin_ban_user(123)  # должен отработать без исключения


async def test_admin_unban_user(client: BackendClient, respx_ctx):
    respx_ctx.post("/api/v1/admin/users/unban").mock(return_value=Response(204))
    await client.admin_unban_user(123)


async def test_plan_price_rubles():
    plan = Plan(
        id="x", code="m3", display_name="3 месяца",
        duration_days=90, price_kopecks=45000, sort_order=2,
    )
    assert plan.price_rubles == 450


def test_subscription_days_left():
    now = datetime.now(tz=timezone.utc)
    sub = Subscription(
        id="x",
        user_id="y",
        status="active",
        started_at=now - timedelta(days=1),
        # expires_at set 5 days + some buffer ahead so days_left is reliably >= 4
        expires_at=now + timedelta(days=5, hours=1),
    )
    assert sub.days_left is not None
    assert sub.days_left >= 4  # >=4 accounts for sub-second timing between now calls


def test_subscription_is_active():
    now = datetime.now(tz=timezone.utc)
    sub = Subscription(
        id="x", user_id="y", status="active",
        started_at=now, expires_at=now + timedelta(days=30),
    )
    assert sub.is_active is True


def test_subscription_is_not_active():
    now = datetime.now(tz=timezone.utc)
    sub = Subscription(
        id="x", user_id="y", status="expired",
        started_at=now - timedelta(days=60), expires_at=now - timedelta(days=1),
    )
    assert sub.is_active is False


async def test_close_does_not_raise(client: BackendClient):
    await client.close()

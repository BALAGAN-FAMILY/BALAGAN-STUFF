from collections.abc import AsyncGenerator
from hashlib import md5

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings, get_settings
from app.db.session import get_session
from app.main import create_app
from app.services.plan_service import PlanService
from app.services.subscription_service import SubscriptionService
from app.services.user_service import UserService


def _settings() -> Settings:
    return Settings(
        robokassa_merchant_login="balagan-test",
        robokassa_password1="password-1",
        robokassa_password2="password-2",
        robokassa_test_mode=True,
    )


@pytest.fixture
async def api_client(db_session: AsyncSession) -> AsyncGenerator[AsyncClient, None]:
    app = create_app()
    settings = _settings()

    async def override_session() -> AsyncGenerator[AsyncSession, None]:
        yield db_session

    app.dependency_overrides[get_session] = override_session
    app.dependency_overrides[get_settings] = lambda: settings

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        yield client

    app.dependency_overrides.clear()


async def test_health_and_openapi(api_client: AsyncClient) -> None:
    health = await api_client.get("/health")
    assert health.status_code == 200
    assert health.json() == {"status": "ok"}

    openapi = await api_client.get("/openapi.json")
    assert openapi.status_code == 200
    paths = openapi.json()["paths"]
    assert "/health" in paths
    assert "/api/v1/users" in paths
    assert "/webhooks/robokassa" in paths


async def test_users_api_upsert_and_get(api_client: AsyncClient) -> None:
    created = await api_client.post(
        "/api/v1/users",
        json={
            "telegram_id": 910001,
            "username": "tim",
            "full_name": "Tim",
        },
    )
    assert created.status_code == 201
    body = created.json()
    assert body["telegram_id"] == 910001
    assert body["username"] == "tim"

    fetched = await api_client.get("/api/v1/users/910001")
    assert fetched.status_code == 200
    assert fetched.json()["id"] == body["id"]


async def test_users_api_not_found(api_client: AsyncClient) -> None:
    response = await api_client.get("/api/v1/users/919999")
    assert response.status_code == 404
    assert response.json()["error"]["code"] == "user_not_found"


async def test_plans_api_lists_seed_plans(api_client: AsyncClient) -> None:
    response = await api_client.get("/api/v1/plans")
    assert response.status_code == 200
    codes = [plan["code"] for plan in response.json()]
    assert codes == ["m1", "m3", "m12"]


async def test_subscription_api_returns_active_subscription(
    api_client: AsyncClient,
    db_session: AsyncSession,
) -> None:
    user = await UserService(db_session).upsert(910002, None, None)
    plan = await PlanService(db_session).get_by_code("m1")
    subscription = await SubscriptionService(db_session).activate_or_extend(user.id, plan)

    response = await api_client.get("/api/v1/users/910002/subscription")
    assert response.status_code == 200
    assert response.json()["id"] == str(subscription.id)


async def test_subscription_api_returns_404_without_active_subscription(
    api_client: AsyncClient,
) -> None:
    await api_client.post("/api/v1/users", json={"telegram_id": 910003})

    response = await api_client.get("/api/v1/users/910003/subscription")
    assert response.status_code == 404
    assert response.json()["error"]["code"] == "no_active_subscription"


async def test_tokens_api_get_and_reissue(api_client: AsyncClient) -> None:
    await api_client.post("/api/v1/users", json={"telegram_id": 910004})

    first = await api_client.get("/api/v1/users/910004/token")
    assert first.status_code == 200
    second = await api_client.get("/api/v1/users/910004/token")
    assert second.json()["token"] == first.json()["token"]

    reissued = await api_client.post("/api/v1/users/910004/token/reissue")
    assert reissued.status_code == 200
    assert reissued.json()["token"] != first.json()["token"]


async def test_payments_api_initiate(api_client: AsyncClient) -> None:
    await api_client.post("/api/v1/users", json={"telegram_id": 910005})

    response = await api_client.post(
        "/api/v1/payments/initiate",
        json={"telegram_id": 910005, "plan_code": "m1"},
    )

    assert response.status_code == 200
    body = response.json()
    assert body["inv_id"] > 0
    assert "SignatureValue=" in body["payment_url"]


async def test_payments_api_rejects_missing_plan(api_client: AsyncClient) -> None:
    await api_client.post("/api/v1/users", json={"telegram_id": 910006})

    response = await api_client.post(
        "/api/v1/payments/initiate",
        json={"telegram_id": 910006, "plan_code": "missing"},
    )

    assert response.status_code == 404
    assert response.json()["error"]["code"] == "plan_not_found"


async def test_robokassa_webhook_completes_payment(api_client: AsyncClient) -> None:
    settings = _settings()
    await api_client.post("/api/v1/users", json={"telegram_id": 910007})
    initiated = await api_client.post(
        "/api/v1/payments/initiate",
        json={"telegram_id": 910007, "plan_code": "m1"},
    )
    inv_id = initiated.json()["inv_id"]
    out_sum = "200.00"
    signature = md5(
        f"{out_sum}:{inv_id}:{settings.robokassa_password2}".encode()
    ).hexdigest().upper()

    response = await api_client.post(
        "/webhooks/robokassa",
        data={
            "OutSum": out_sum,
            "InvId": str(inv_id),
            "SignatureValue": signature,
        },
    )

    assert response.status_code == 200
    assert response.text == f"OK{inv_id}"

    subscription = await api_client.get("/api/v1/users/910007/subscription")
    assert subscription.status_code == 200


async def test_robokassa_webhook_rejects_invalid_signature(
    api_client: AsyncClient,
) -> None:
    response = await api_client.post(
        "/webhooks/robokassa",
        data={"OutSum": "200.00", "InvId": "123", "SignatureValue": "bad"},
    )
    assert response.status_code == 400
    assert response.json()["error"]["code"] == "invalid_webhook_signature"

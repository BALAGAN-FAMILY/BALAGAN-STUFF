import json

import httpx

from balagan_bot.billing_client import BillingClient


async def test_client_sends_service_key_and_parses_plans() -> None:
    async def handler(request: httpx.Request) -> httpx.Response:
        assert request.headers["X-Service-Key"] == "synthetic-key"
        return httpx.Response(
            200,
            json=[
                {
                    "code": "m1",
                    "display_name": "1 месяц",
                    "duration_days": 30,
                    "price_kopecks": 20_000,
                }
            ],
        )

    client = BillingClient("https://billing.example", "synthetic-key")
    await client.http.aclose()
    client.http = httpx.AsyncClient(
        base_url="https://billing.example",
        headers={"X-Service-Key": "synthetic-key"},
        transport=httpx.MockTransport(handler),
    )
    plans = await client.plans()
    assert plans[0].price_rubles == 200
    await client.close()


async def test_create_order_contains_unique_request_key() -> None:
    async def handler(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content)
        assert payload["idempotency_key"] == "telegram:1:request"
        return httpx.Response(
            200,
            json={
                "order_id": "order-1",
                "status": "pending",
                "amount_kopecks": 20_000,
                "checkout_url": "https://billing.example/test-pay/order-1",
            },
        )

    client = BillingClient("https://billing.example", "synthetic-key")
    await client.http.aclose()
    client.http = httpx.AsyncClient(
        base_url="https://billing.example",
        headers={"X-Service-Key": "synthetic-key"},
        transport=httpx.MockTransport(handler),
    )
    order = await client.create_order(1, "m1", "telegram:1:request")
    assert order["status"] == "pending"
    await client.close()


async def test_confirm_test_payment_is_bound_to_telegram_user() -> None:
    async def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/internal/v1/test-payments/order-1/confirm"
        assert json.loads(request.content) == {"telegram_id": 610480430}
        return httpx.Response(200, json={"order_id": "order-1", "status": "paid"})

    client = BillingClient("https://billing.example", "synthetic-key")
    await client.http.aclose()
    client.http = httpx.AsyncClient(
        base_url="https://billing.example",
        headers={"X-Service-Key": "synthetic-key"},
        transport=httpx.MockTransport(handler),
    )
    order = await client.confirm_test_payment(610480430, "order-1")
    assert order["status"] == "paid"
    await client.close()

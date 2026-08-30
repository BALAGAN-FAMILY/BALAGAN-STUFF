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
        assert json.loads(request.content) == {"telegram_id": 123456789}
        return httpx.Response(200, json={"order_id": "order-1", "status": "paid"})

    client = BillingClient("https://billing.example", "synthetic-key")
    await client.http.aclose()
    client.http = httpx.AsyncClient(
        base_url="https://billing.example",
        headers={"X-Service-Key": "synthetic-key"},
        transport=httpx.MockTransport(handler),
    )
    order = await client.confirm_test_payment(123456789, "order-1")
    assert order["status"] == "paid"
    await client.close()


async def test_admin_partner_creation_has_no_financial_fields() -> None:
    async def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/internal/v1/admin/partners"
        assert json.loads(request.content) == {
            "telegram_id": 123,
            "name": "Partner Name",
            "ref_code": "partner",
            "promo_code": "PARTNER",
        }
        return httpx.Response(200, json={"ref_code": "partner"})

    client = BillingClient("https://billing.example", "synthetic-key")
    await client.http.aclose()
    client.http = httpx.AsyncClient(
        base_url="https://billing.example",
        headers={"X-Service-Key": "synthetic-key"},
        transport=httpx.MockTransport(handler),
    )
    result = await client.admin_create_partner(
        123, "Partner Name", "partner", "PARTNER"
    )
    assert result == {"ref_code": "partner"}
    await client.close()


async def test_admin_calls_carry_actor_and_do_not_expose_subscription() -> None:
    seen: list[str] = []

    async def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request.url.path)
        if request.url.path.endswith("/grants"):
            assert json.loads(request.content)["actor_telegram_id"] == 123_456_789
            return httpx.Response(200, json={"order_id": "order-1"})
        if request.url.path.endswith("/suspend"):
            assert json.loads(request.content) == {"actor_telegram_id": 123_456_789}
            return httpx.Response(200, json={"entitlement_status": "suspended"})
        if request.url.path.endswith("/actions"):
            return httpx.Response(200, json=[{"action": "entitlement.grant"}])
        if request.url.path.endswith("/orders/order-1"):
            return httpx.Response(200, json={"order_id": "order-1", "status": "active"})
        assert request.url.params["query"] == "@tester"
        return httpx.Response(200, json={"telegram_id": 7_500_000_001})

    client = BillingClient("https://billing.example", "synthetic-key")
    await client.http.aclose()
    client.http = httpx.AsyncClient(
        base_url="https://billing.example",
        headers={"X-Service-Key": "synthetic-key"},
        transport=httpx.MockTransport(handler),
    )
    await client.admin_grant(123_456_789, 7_500_000_001, "m1", "admin:request-1")
    found = await client.admin_customer("@tester")
    assert found == {"telegram_id": 7_500_000_001}
    await client.admin_suspend(123_456_789, 7_500_000_001)
    assert await client.admin_actions() == [{"action": "entitlement.grant"}]
    assert (await client.order("order-1"))["status"] == "active"
    assert seen == [
        "/internal/v1/admin/grants",
        "/internal/v1/admin/customers",
        "/internal/v1/admin/customers/7500000001/suspend",
        "/internal/v1/admin/actions",
        "/api/v1/orders/order-1",
    ]
    await client.close()

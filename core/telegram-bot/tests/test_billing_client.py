import json

import httpx

from balagan_bot.billing_client import BillingClient


async def test_client_sends_service_key_and_parses_plans() -> None:
    async def handler(request: httpx.Request) -> httpx.Response:
        assert request.headers["X-Service-Key"] == "synthetic-key"
        assert request.url.params["telegram_id"] == "123456789"
        return httpx.Response(
            200,
            json=[
                {
                    "code": "m1",
                    "display_name": "1 месяц",
                    "duration_days": 30,
                    "price_rubles": 200,
                    "discounted_price_rubles": 150,
                    "discount_percent": 25,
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
    plans = await client.plans(123_456_789)
    assert plans[0].price_rubles == 200
    assert plans[0].discounted_price_rubles == 150
    assert plans[0].discount_percent == 25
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
                "amount_rubles": 200,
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
        assert request.headers["X-Actor-Telegram-Id"] == "123456789"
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
        123_456_789, 123, "Partner Name", "partner", "PARTNER"
    )
    assert result == {"ref_code": "partner"}
    await client.close()


async def test_admin_partner_deletion_carries_actor() -> None:
    async def handler(request: httpx.Request) -> httpx.Response:
        assert request.method == "DELETE"
        assert request.url.path == "/internal/v1/admin/partners/partner"
        assert request.headers["X-Actor-Telegram-Id"] == "123456789"
        return httpx.Response(
            200,
            json={"status": "deleted", "ref_code": "partner"},
        )

    client = BillingClient("https://billing.example", "synthetic-key")
    await client.http.aclose()
    client.http = httpx.AsyncClient(
        base_url="https://billing.example",
        headers={"X-Service-Key": "synthetic-key"},
        transport=httpx.MockTransport(handler),
    )
    result = await client.admin_delete_partner(123_456_789, "partner")
    assert result == {"status": "deleted", "ref_code": "partner"}
    await client.close()


async def test_admin_calls_carry_actor_and_do_not_expose_subscription() -> None:
    seen: list[str] = []

    async def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request.url.path)
        if request.url.path.startswith("/internal/v1/admin/"):
            assert request.headers["X-Actor-Telegram-Id"] == "123456789"
        if request.url.path.endswith("/grants"):
            assert json.loads(request.content)["actor_telegram_id"] == 123_456_789
            return httpx.Response(200, json={"order_id": "order-1"})
        if request.url.path.endswith("/renewals"):
            payload = json.loads(request.content)
            assert payload["subscription_id"] == 42
            assert payload["actor_telegram_id"] == 123_456_789
            return httpx.Response(
                200,
                json={"order_id": "order-2", "operation": "renew"},
            )
        if request.url.path.endswith("/suspend"):
            assert json.loads(request.content) == {"actor_telegram_id": 123_456_789}
            return httpx.Response(200, json={"entitlement_status": "suspended"})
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
    await client.admin_renew(
        123_456_789,
        7_500_000_001,
        42,
        "reg_m3",
        "admin:renew-request-1",
    )
    found = await client.admin_customer(123_456_789, "@tester")
    assert found == {"telegram_id": 7_500_000_001}
    await client.admin_suspend(123_456_789, 7_500_000_001)
    assert (await client.order("order-1"))["status"] == "active"
    assert seen == [
        "/internal/v1/admin/grants",
        "/internal/v1/admin/renewals",
        "/internal/v1/admin/customers",
        "/internal/v1/admin/customers/7500000001/suspend",
        "/api/v1/orders/order-1",
    ]
    await client.close()


async def test_admin_discount_promo_crud_carries_actor() -> None:
    requests: list[tuple[str, str, dict | None]] = []

    async def handler(request: httpx.Request) -> httpx.Response:
        assert request.headers["X-Actor-Telegram-Id"] == "123456789"
        payload = json.loads(request.content) if request.content else None
        requests.append((request.method, request.url.path, payload))
        if request.method == "GET" and request.url.path.endswith("discount-promos"):
            return httpx.Response(200, json=[])
        return httpx.Response(
            200,
            json={
                "promo_id": 7,
                "code": "SALE20",
                "discount_percent": payload.get("discount_percent", 20)
                if payload
                else 20,
                "duration_hours": payload.get("duration_hours", 48) if payload else 48,
                "max_redemptions": payload.get("max_redemptions", 100)
                if payload
                else 100,
                "redemption_count": 0,
                "is_active": payload.get("is_active", True) if payload else True,
            },
        )

    client = BillingClient("https://billing.example", "synthetic-key")
    await client.http.aclose()
    client.http = httpx.AsyncClient(
        base_url="https://billing.example",
        headers={"X-Service-Key": "synthetic-key"},
        transport=httpx.MockTransport(handler),
    )
    await client.admin_discount_promos(123_456_789)
    await client.admin_create_discount_promo(
        123_456_789,
        code="SALE20",
        discount_percent=20,
        duration_hours=48,
        max_redemptions=100,
    )
    await client.admin_update_discount_promo(
        123_456_789, 7, duration_hours=72, max_redemptions=200
    )
    assert requests == [
        ("GET", "/internal/v1/admin/discount-promos", None),
        (
            "POST",
            "/internal/v1/admin/discount-promos",
            {
                "code": "SALE20",
                "discount_percent": 20,
                "duration_hours": 48,
                "max_redemptions": 100,
            },
        ),
        (
            "PATCH",
            "/internal/v1/admin/discount-promos/7",
            {"duration_hours": 72, "max_redemptions": 200},
        ),
    ]
    await client.close()

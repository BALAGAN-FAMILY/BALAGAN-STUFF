import json
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from test_handler_scenarios import (
    FakeBilling,
    FakeCall,
    FakeDashboard,
    FakeState,
    _callback_message,
)

from balagan_bot.billing_client import BillingClient
from balagan_bot.handlers import _main_keyboard, buy, callback_tier_plans, check_payment
from balagan_bot.keyboards import main_menu, subscriptions


class RenewalBilling(FakeBilling):
    def __init__(self):
        super().__init__()
        self.items = [
            {"subscription_id": 11, "status": "active", "plan_code": "reg_m1"},
            {"subscription_id": 12, "status": "expired", "plan_code": "reg_m1"},
        ]
        self.requests = []

    async def subscriptions(self, telegram_id):
        return self.items

    async def create_order(self, *args, **kwargs):
        self.requests.append((args, kwargs))
        result = await super().create_order(*args)
        result.update(
            operation="renew" if kwargs.get("subscription_id") is not None else "issue",
            subscription_id=kwargs.get("subscription_id"),
        )
        return result


@pytest.mark.parametrize("selected_id", [11, 12])
async def test_selected_subscription_survives_duration_checkout_and_back(selected_id):
    billing = RenewalBilling()
    dashboard = FakeDashboard()
    keyboard = subscriptions(billing.items)
    callback = next(
        button.callback_data
        for row in keyboard.inline_keyboard
        for button in row
        if button.callback_data == f"renew:{selected_id}:regions"
    )
    await callback_tier_plans(
        FakeCall(_callback_message(), callback), billing, dashboard, FakeState()
    )
    duration_callback = dashboard.markups[-1].inline_keyboard[0][0].callback_data
    assert duration_callback == f"renewbuy:{selected_id}:reg_m1"
    await buy(FakeCall(_callback_message(), duration_callback), billing, dashboard)
    assert billing.requests[0][1] == {"subscription_id": selected_id}
    assert "Ссылка сохранится" in dashboard.messages[-1][1]
    assert dashboard.markups[-1].inline_keyboard[-1][0].callback_data == callback

    async def pending_order(order_id):
        return {
            "status": "pending",
            "operation": "renew",
            "subscription_id": selected_id,
            "access_tier": "regions",
            "checkout_url": "https://pay.example/checkout",
        }

    billing.order = pending_order
    await check_payment(
        FakeCall(_callback_message(), "paycheck:20"), billing, dashboard
    )
    assert dashboard.markups[-1].inline_keyboard[-1][0].callback_data == callback


async def test_legacy_buttons_never_silently_buy_new_subscription():
    billing = RenewalBilling()
    dashboard = FakeDashboard()
    await callback_tier_plans(
        FakeCall(_callback_message(), "renew:regions"),
        billing,
        dashboard,
        FakeState(),
    )
    assert (
        dashboard.markups[-1].inline_keyboard[0][0].callback_data == "renew:11:regions"
    )
    await buy(FakeCall(_callback_message(), "buy:reg_m1"), billing, dashboard)
    assert not billing.requests
    assert "Это не продлит" in dashboard.messages[-1][1]
    assert dashboard.markups[-1].inline_keyboard[0][0].callback_data == "newbuy:reg_m1"
    await buy(FakeCall(_callback_message(), "newbuy:reg_m1"), billing, dashboard)
    assert billing.requests[0][1] == {}


async def test_first_purchase_does_not_require_extra_confirmation():
    billing = RenewalBilling()
    billing.items = []
    await buy(FakeCall(_callback_message(), "buy:reg_m1"), billing, FakeDashboard())
    assert len(billing.requests) == 1
    assert billing.requests[0][1] == {}


async def test_foreign_subscription_does_not_open_renewal_menu():
    billing = RenewalBilling()
    dashboard = FakeDashboard()
    call = FakeCall(_callback_message(), "renew:99:regions")
    await callback_tier_plans(call, billing, dashboard, FakeState())
    assert call.answers[-1][1] is True
    assert not dashboard.markups


def test_main_menu_never_guesses_subscription_id():
    keyboard = main_menu(
        subscription_url="https://sub.example/token", renewal_tier="regions"
    )
    assert keyboard.inline_keyboard[0][1].callback_data == "goto:subscriptions"
    keyboard = _main_keyboard(
        {
            "subscription_url": "https://sub.example/token",
            "entitlement_status": "active",
            "access_tier": "regions",
            "subscription_count": 1,
            "entitlement_expires_at": (
                datetime.now(UTC) + timedelta(days=30)
            ).isoformat(),
            "subscriptions": [{"subscription_id": 42}],
        }
    )
    assert keyboard.inline_keyboard[0][1].callback_data == "renew:42:regions"


async def test_billing_client_sends_renewal_id_without_changing_purchase_payload():
    requests = []

    async def handler(request):
        requests.append(json.loads(request.content))
        return httpx.Response(200, json={"order_id": 20})

    client = BillingClient("https://billing.example", "synthetic-key")
    await client.http.aclose()
    client.http = httpx.AsyncClient(
        base_url="https://billing.example", transport=httpx.MockTransport(handler)
    )
    try:
        await client.create_order(123, "reg_m1", "renewal-request", subscription_id=42)
        await client.create_order(123, "reg_m1", "purchase-request")
    finally:
        await client.close()
    assert requests[0]["subscription_id"] == 42
    assert "subscription_id" not in requests[1]

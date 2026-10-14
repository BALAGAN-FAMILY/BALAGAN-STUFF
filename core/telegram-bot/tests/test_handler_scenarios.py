from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

from aiogram.types import Chat, Message, User

from balagan_bot.billing_client import BillingError, Plan
from balagan_bot.config import Settings
from balagan_bot.handlers import (
    admin_grant_command,
    admin_grant_plan,
    admin_grant_status,
    admin_grant_target,
    admin_menu_message,
    admin_partner_create,
    admin_partner_delete,
    admin_refresh_confirm,
    admin_refresh_start,
    admin_refresh_status,
    admin_search_finish,
    admin_stats,
    admin_suspend_do,
    admin_suspend_target,
    buy,
    callback_faq,
    callback_instructions,
    callback_main,
    callback_plans,
    callback_reset_subscription_devices,
    callback_support,
    callback_tier_plans,
    check_payment,
    fallback,
    faq,
    instructions,
    menu,
    plans,
    promo,
    start,
    subscriptions_message,
    support,
    terms_command,
)


class FakeState:
    def __init__(self) -> None:
        self.value = None

    async def clear(self) -> None:
        self.value = None

    async def set_state(self, value) -> None:
        self.value = value


class FakeDashboard:
    def __init__(self) -> None:
        self.deleted = 0
        self.resets: list[dict] = []
        self.messages: list[tuple[str, str]] = []
        self.markups: list[object | None] = []

    async def delete_user_message(self, message) -> None:
        _ = message
        self.deleted += 1

    async def reset(self, message, user_id, **kwargs) -> None:
        _ = message, user_id
        self.resets.append(kwargs)

    async def show_from_message(self, message, user_id, text, reply_markup=None):
        _ = message, user_id, reply_markup
        self.messages.append(("message", text))
        self.markups.append(reply_markup)

    async def show_from_callback(self, message, user_id, text, reply_markup=None):
        _ = message, user_id, reply_markup
        self.messages.append(("callback", text))
        self.markups.append(reply_markup)

    async def show_photo_from_message(
        self, message, user_id, text, photo, reply_markup=None
    ):
        _ = photo
        await self.show_from_message(message, user_id, text, reply_markup)

    async def show_photo_from_callback(
        self, message, user_id, text, photo, reply_markup=None
    ):
        _ = photo
        await self.show_from_callback(message, user_id, text, reply_markup)


class FakeBilling:
    def __init__(self) -> None:
        self.customer_data = {
            "telegram_id": 123_456_789,
            "username": "synthetic_user",
            "full_name": "Synthetic User",
            "subscription_url": "https://core.example/subscriptions/synthetic",
            "entitlement_status": "active",
            "entitlement_expires_at": (
                datetime.now(UTC) + timedelta(days=30)
            ).isoformat(),
            "access_tier": "regions",
            "is_admin": True,
        }
        self.plan_data = [
            Plan("std_m1", "Обычный · 1 месяц", 30, 200, "standard"),
            Plan("std_m3", "Обычный · 3 месяца", 90, 540, "standard"),
            Plan("std_m6", "Обычный · 6 месяцев", 180, 960, "standard"),
            Plan("reg_m1", "Регионы · 1 месяц", 30, 300, "regions"),
            Plan("reg_m3", "Регионы · 3 месяца", 90, 810, "regions"),
            Plan("reg_m6", "Регионы · 6 месяцев", 180, 1_440, "regions"),
        ]
        self.grants = 0
        self.suspensions = 0
        self.orders = 0
        self.registrations: list[tuple] = []
        self.promos: list[tuple[int, str]] = []
        self.partner_creations: list[tuple] = []
        self.partner_deletions: list[tuple[int, str]] = []
        self.refresh_requests: list[tuple[int, str]] = []

    async def register(self, *args) -> None:
        self.registrations.append(args)

    async def apply_promo(self, telegram_id: int, promo_code: str) -> dict:
        self.promos.append((telegram_id, promo_code))
        return {"status": "applied"}

    async def customer(self, telegram_id: int) -> dict:
        _ = telegram_id
        return self.customer_data

    async def plans(self, telegram_id: int | None = None) -> list[Plan]:
        _ = telegram_id
        return self.plan_data

    async def subscriptions(self, telegram_id: int) -> list[dict]:
        _ = telegram_id
        return [
            {
                "subscription_id": 1,
                "status": "active",
                "subscription_url": self.customer_data["subscription_url"],
                "expires_at": self.customer_data["entitlement_expires_at"],
            }
        ]

    async def create_order(self, *args) -> dict:
        _ = args
        self.orders += 1
        return {
            "order_id": "00000000-0000-4000-8000-000000000020",
            "status": "pending",
            "checkout_url": "https://yookassa.example/checkout/20",
        }

    async def admin_customer(self, actor_telegram_id: int, query: str) -> dict:
        _ = actor_telegram_id, query
        return self.customer_data

    async def admin_stats(self, actor_telegram_id: int) -> dict:
        _ = actor_telegram_id
        return {
            "customers": 1,
            "active_entitlements": 1,
            "provisioning": 0,
            "retry_wait": 0,
        }

    async def admin_create_refresh_job(
        self, actor_telegram_id: int, scope: str
    ) -> dict:
        self.refresh_requests.append((actor_telegram_id, scope))
        return {
            "job_id": 7,
            "status": "queued",
            "total": 2,
            "processed": 0,
            "skipped": 0,
        }

    async def admin_refresh_job_status(
        self, actor_telegram_id: int, job_id: int
    ) -> dict:
        assert actor_telegram_id == 123_456_789 and job_id == 7
        return {
            "job_id": 7,
            "status": "complete",
            "total": 2,
            "processed": 2,
            "skipped": 0,
        }

    async def admin_create_partner(self, *args) -> dict:
        self.partner_creations.append(args)
        return {
            "ref_code": args[3],
            "name": args[2],
            "is_active": True,
            "referred_users": 0,
        }

    async def admin_delete_partner(self, actor_telegram_id: int, ref_code: str) -> dict:
        self.partner_deletions.append((actor_telegram_id, ref_code))
        return {"status": "deleted", "ref_code": ref_code}

    async def admin_grant(self, *args) -> dict:
        _ = args
        self.grants += 1
        return {
            "order_id": "00000000-0000-4000-8000-000000000010",
            "status": "paid",
        }

    async def order(self, order_id: str) -> dict:
        return {"order_id": order_id, "status": "active"}

    async def admin_suspend(self, *args) -> dict:
        _ = args
        self.suspensions += 1
        return {**self.customer_data, "entitlement_status": "suspended"}


class FakeCall:
    def __init__(self, message: Message, data: str = "") -> None:
        self.message = message
        self.data = data
        self.from_user = message.from_user
        self.id = "synthetic-callback"
        self.answers: list[tuple[str | None, bool]] = []

    async def answer(self, text: str | None = None, show_alert: bool = False) -> None:
        self.answers.append((text, show_alert))


def _settings() -> Settings:
    return Settings(
        token="synthetic-token",  # noqa: S106
        billing_service_key="synthetic-key",
        support_url="https://t.me/synthetic_support",
        terms_url="https://example.com/terms",
    )


def _message(text: str = "menu"):
    return SimpleNamespace(
        message_id=1,
        chat=SimpleNamespace(id=123_456_789, type="private"),
        from_user=SimpleNamespace(
            id=123_456_789,
            username="synthetic_user",
            full_name="Synthetic User",
        ),
        text=text,
    )


def _callback_message() -> Message:
    return Message(
        message_id=2,
        date=datetime.now(UTC),
        chat=Chat(id=123_456_789, type="private"),
        from_user=User(
            id=123_456_789,
            is_bot=False,
            first_name="Synthetic",
            username="synthetic_user",
        ),
        text="current",
    )


async def test_admin_refresh_requires_confirmation_and_rechecks_access() -> None:
    billing = FakeBilling()
    dashboard = FakeDashboard()
    message = _callback_message()

    start_call = FakeCall(message, "admin:refresh:admins")
    await admin_refresh_start(start_call, billing, dashboard)
    assert not billing.refresh_requests
    assert "личные подписки" in dashboard.messages[-1][1]

    confirm_call = FakeCall(message, "admin:refresh_confirm:admins")
    await admin_refresh_confirm(confirm_call, billing, dashboard)
    assert billing.refresh_requests == [(123_456_789, "admins")]
    assert "0/2" in dashboard.messages[-1][1]

    status_call = FakeCall(message, "admin:refresh_status:7")
    await admin_refresh_status(status_call, billing, dashboard)
    assert "2/2" in dashboard.messages[-1][1]
    assert "Refresh complete" in dashboard.messages[-1][1]

    billing.customer_data["is_admin"] = False
    denied_call = FakeCall(message, "admin:refresh_confirm:all")
    await admin_refresh_confirm(denied_call, billing, dashboard)
    assert billing.refresh_requests == [(123_456_789, "admins")]
    assert denied_call.answers[-1] == ("Недостаточно прав", True)


async def test_all_public_message_scenarios_use_one_dashboard() -> None:
    billing = FakeBilling()
    dashboard = FakeDashboard()
    state = FakeState()
    settings = _settings()

    await start(_message("/start"), billing, settings, dashboard, state)
    await menu(_message("/menu"), billing, settings, dashboard, state)
    await subscriptions_message(_message("/subscriptions"), billing, dashboard, state)
    await plans(_message("💳 Оплата"), billing, dashboard, state)
    await instructions(_message("📱 Инструкция"), billing, dashboard, state)
    await faq(_message("❔ FAQ"), dashboard, state)
    await support(_message("💬 Поддержка"), settings, dashboard, state)
    await terms_command(_message("/terms"), settings, dashboard, state)
    await fallback(_message("unknown"), billing, settings, dashboard, state)

    assert len(dashboard.resets) == 1
    assert dashboard.resets[0]["current_text"].startswith("<b>Главное меню")
    assert (
        dashboard.resets[0]["current_markup"].inline_keyboard[0][0].copy_text
        is not None
    )
    assert len(dashboard.messages) == 8
    assert dashboard.deleted == 9


async def test_start_passes_only_valid_ref_payload_and_promo_uses_billing() -> None:
    billing = FakeBilling()
    dashboard = FakeDashboard()
    state = FakeState()
    settings = _settings()

    await start(_message("/start ref_artem01"), billing, settings, dashboard, state)
    await start(_message("/start ordinary"), billing, settings, dashboard, state)
    await promo(_message("/promo ARTEM"), billing, dashboard, state)

    assert billing.registrations[0][-1] == "artem01"
    assert billing.registrations[1][-1] is None
    assert billing.promos == [(123_456_789, "ARTEM")]


async def test_all_public_callback_scenarios_edit_current_card() -> None:
    billing = FakeBilling()
    dashboard = FakeDashboard()
    state = FakeState()
    settings = _settings()
    call = FakeCall(_callback_message())

    await callback_main(call, billing, settings, dashboard, state)
    await callback_plans(call, billing, dashboard)
    tier_call = FakeCall(_callback_message(), "tier:regions")
    await callback_tier_plans(tier_call, billing, dashboard)
    await callback_instructions(call, billing, dashboard)
    await callback_faq(call, dashboard)
    await callback_support(call, settings, dashboard)

    assert len(dashboard.messages) == 6
    assert {kind for kind, _ in dashboard.messages} == {"callback"}
    assert len(call.answers) == 5
    assert len(tier_call.answers) == 1
    tier_keyboard = dashboard.markups[2]
    assert [row[0].text for row in tier_keyboard.inline_keyboard[:3]] == [
        "1 м | 5 уст.",
        "3 м | 5 уст.",
        "6 м | 5 уст.",
    ]

    legacy_my = FakeCall(_callback_message(), "goto:my")
    await callback_main(legacy_my, billing, settings, dashboard, state)
    assert dashboard.messages[-1][1].startswith("<b>Главное меню")


async def test_device_reset_refreshes_only_selected_card() -> None:
    class ResetBilling(FakeBilling):
        def __init__(self) -> None:
            super().__init__()
            self.resets: list[tuple[int, int]] = []

        async def reset_subscription_devices(
            self, telegram_id: int, subscription_id: int
        ) -> dict:
            self.resets.append((telegram_id, subscription_id))
            return {"subscription_id": subscription_id, "device_count": 0}

        async def subscriptions(self, telegram_id: int) -> list[dict]:
            _ = telegram_id
            return [
                {
                    "subscription_id": 1,
                    "status": "active",
                    "plan_code": "reg_d5_m1",
                    "device_count": 0,
                    "device_limit": 5,
                    "subscription_url": "https://edge.example/subscription/synthetic",
                    "expires_at": (datetime.now(UTC) + timedelta(days=30)).isoformat(),
                }
            ]

    billing = ResetBilling()
    dashboard = FakeDashboard()
    call = FakeCall(_callback_message(), "resetdev:1")
    await callback_reset_subscription_devices(call, billing, dashboard)
    assert billing.resets == [(123_456_789, 1)]
    assert "Устройств: <b>0/5</b>" in dashboard.messages[-1][1]
    assert call.answers[-1] == ("Список устройств сброшен", False)


async def test_live_payment_is_available_to_public_user_and_can_be_checked() -> None:
    billing = FakeBilling()
    dashboard = FakeDashboard()
    call = FakeCall(_callback_message(), "buy:reg_m1")

    await buy(call, billing, dashboard)

    assert billing.orders == 1
    keyboard = dashboard.markups[-1]
    assert keyboard.inline_keyboard[0][0].url.startswith("https://yookassa.example/")
    assert keyboard.inline_keyboard[1][0].callback_data.startswith("paycheck:")

    check = FakeCall(
        _callback_message(),
        "paycheck:00000000-0000-4000-8000-000000000020",
    )
    await check_payment(check, billing, dashboard)
    assert "VPN-доступ активирован" in dashboard.messages[-1][1]


async def test_admin_scenarios_are_allowlisted_and_use_pipeline() -> None:
    billing = FakeBilling()
    dashboard = FakeDashboard()
    state = FakeState()
    settings = _settings()

    await admin_menu_message(_message("🛠 Админ"), billing, settings, dashboard, state)
    await admin_search_finish(
        _message("@synthetic_user"), billing, settings, dashboard, state
    )
    await admin_grant_target(_message("123456789"), billing, settings, dashboard, state)
    await admin_suspend_target(
        _message("123456789"), billing, settings, dashboard, state
    )
    await admin_grant_command(
        _message("/grant @synthetic_user reg_m1"), billing, settings, dashboard
    )

    callback_message = _callback_message()
    stats_call = FakeCall(callback_message, "admin:stats")
    await admin_stats(stats_call, billing, settings, dashboard)
    grant_call = FakeCall(callback_message, "admin:grant_plan:123456789:reg_m1:intent1")
    await admin_grant_plan(grant_call, billing, settings, dashboard)
    status_call = FakeCall(
        callback_message,
        "admin:order:00000000-0000-4000-8000-000000000010",
    )
    await admin_grant_status(status_call, billing, settings, dashboard)
    suspend_call = FakeCall(callback_message, "admin:suspend_do:123456789")
    await admin_suspend_do(suspend_call, billing, settings, dashboard)

    assert billing.grants == 2
    assert billing.suspensions == 1
    assert len(dashboard.messages) == 9
    search_keyboard = dashboard.markups[1]
    assert search_keyboard.inline_keyboard[0][0].copy_text is not None

    denied = FakeDashboard()
    denied_billing = FakeBilling()
    denied_billing.customer_data["is_admin"] = False
    await admin_menu_message(
        _message("/admin"), denied_billing, _settings(), denied, FakeState()
    )
    assert denied.messages == [("message", "⛔ Доступ запрещён.")]


async def test_admin_can_grant_to_new_numeric_telegram_id() -> None:
    class UnknownBilling(FakeBilling):
        async def admin_customer(self, actor_telegram_id: int, query: str) -> None:
            _ = actor_telegram_id, query
            return None

    dashboard = FakeDashboard()
    await admin_grant_target(
        _message("7500000001"),
        UnknownBilling(),
        _settings(),
        dashboard,
        FakeState(),
    )
    assert "Выберите тариф" in dashboard.messages[-1][1]


async def test_admin_can_create_partner_by_username_and_delete_it() -> None:
    billing = FakeBilling()
    dashboard = FakeDashboard()
    settings = _settings()

    await admin_partner_create(
        _message("/partner_create @synthetic_user partner PARTNER Partner Name"),
        billing,
        settings,
        dashboard,
    )
    await admin_partner_delete(
        _message("/partner_delete partner"),
        billing,
        settings,
        dashboard,
    )

    assert billing.partner_creations == [
        (123_456_789, 123_456_789, "Partner Name", "partner", "PARTNER")
    ]
    assert billing.partner_deletions == [(123_456_789, "partner")]
    assert "Партнёр удалён" in dashboard.messages[-1][1]


async def test_admin_cannot_delete_partner_with_referred_users() -> None:
    class UsedPartnerBilling(FakeBilling):
        async def admin_delete_partner(
            self, actor_telegram_id: int, ref_code: str
        ) -> dict:
            _ = actor_telegram_id, ref_code
            raise BillingError("partner has referred users", status_code=409)

    dashboard = FakeDashboard()
    await admin_partner_delete(
        _message("/partner_delete used"),
        UsedPartnerBilling(),
        _settings(),
        dashboard,
    )
    assert "с приглашёнными удалить нельзя" in dashboard.messages[-1][1]


async def test_admin_unknown_username_explains_numeric_id_requirement() -> None:
    class UnknownBilling(FakeBilling):
        async def admin_customer(self, actor_telegram_id: int, query: str) -> None:
            _ = actor_telegram_id, query
            return None

    dashboard = FakeDashboard()
    await admin_grant_target(
        _message("@not_registered"),
        UnknownBilling(),
        _settings(),
        dashboard,
        FakeState(),
    )
    assert "запустить бот через /start" in dashboard.messages[-1][1]

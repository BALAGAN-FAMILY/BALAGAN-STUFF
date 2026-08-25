from datetime import UTC, datetime, timedelta

from balagan_bot.billing_client import Plan
from balagan_bot.config import Settings
from balagan_bot.handlers import _admin, _date
from balagan_bot.keyboards import (
    admin_panel,
    apps,
    main_menu,
    my_vpn,
    payment,
    plan_buttons,
    subscription_button,
    tier_buttons,
)
from balagan_bot.keyboards import test_payment as payment_test_keyboard
from balagan_bot.texts import (
    PRE_START_DESCRIPTION,
    active_subscription_url,
    public_payment_notice,
)


def test_tariff_buttons_use_billing_prices() -> None:
    plans = [
        Plan("std_m1", "Обычный · 1 месяц", 30, 20_000, "standard"),
        Plan("std_m3", "Обычный · 3 месяца", 90, 51_000, "standard"),
        Plan("std_m12", "Обычный · 12 месяцев", 365, 192_000, "standard"),
        Plan("reg_m1", "Регионы · 1 месяц", 30, 30_000, "regions"),
        Plan("reg_m3", "Регионы · 3 месяца", 90, 76_500, "regions"),
        Plan("reg_m12", "Регионы · 12 месяцев", 365, 288_000, "regions"),
    ]
    first_step = tier_buttons()
    assert [row[0].text for row in first_step.inline_keyboard] == [
        "⚡ Обычный VPN",
        "🛡 Для регионов + CDN",
        "« Главное меню",
    ]
    assert [row[0].callback_data for row in first_step.inline_keyboard[:2]] == [
        "tier:standard",
        "tier:regions",
    ]
    standard = plan_buttons(plans, access_tier="standard")
    regions = plan_buttons(plans, access_tier="regions")
    assert [row[0].text for row in standard.inline_keyboard] == [
        "1 месяц · 200 ₽",
        "3 месяца · 510 ₽ · −15%",
        "12 месяцев · 1920 ₽ · −20%",
        "« Выбор тарифа",
    ]
    assert [row[0].text for row in regions.inline_keyboard] == [
        "1 месяц · 300 ₽",
        "3 месяца · 765 ₽ · −15%",
        "12 месяцев · 2880 ₽ · −20%",
        "« Выбор тарифа",
    ]


def test_subscription_is_copy_button_not_public_url_button() -> None:
    keyboard = subscription_button("https://core.example/subscriptions/secret")
    button = keyboard.inline_keyboard[0][0]
    assert button.copy_text is not None
    assert button.url is None


def test_main_menu_and_expiry_format() -> None:
    labels = [
        button.text for row in main_menu().inline_keyboard for button in row
    ]
    assert "💳 Оплата" in labels
    assert "🌐 Мой VPN" in labels
    assert "📱 Инструкция" in labels
    assert "❔ FAQ" in labels
    expiry = datetime(2026, 12, 1, tzinfo=UTC).isoformat()
    assert _date(expiry) == "01.12.2026"


def test_admin_menu_is_only_added_for_admin_keyboard() -> None:
    public_labels = [
        button.text for row in main_menu().inline_keyboard for button in row
    ]
    admin_labels = [
        button.text
        for row in main_menu(is_admin=True).inline_keyboard
        for button in row
    ]
    assert "🛠 Админ" not in public_labels
    assert "🛠 Админ" in admin_labels
    actions = {
        button.callback_data
        for row in admin_panel().inline_keyboard
        for button in row
    }
    assert actions == {
        "admin:stats",
        "admin:search",
        "admin:grant",
        "admin:suspend",
        "admin:audit",
        "goto:main",
    }


def test_pre_start_description_matches_legacy_bot() -> None:
    assert PRE_START_DESCRIPTION == (
        "👋 Добро пожаловать в BALAGAN VPN\n\n"
        "Здесь вы можете:\n\n"
        "🌐 Подключить VPN\n"
        "📱 Получить инструкцию для своего устройства\n"
        "📅 Управлять подпиской\n"
        "💬 Связаться с поддержкой @balagan_support"
    )


def test_test_payment_uses_private_callback_instead_of_public_url() -> None:
    keyboard = payment_test_keyboard("00000000-0000-4000-8000-000000000001")
    button = keyboard.inline_keyboard[0][0]
    assert button.callback_data == "testpay:00000000-0000-4000-8000-000000000001"
    assert button.url is None
    assert "только администратору" in public_payment_notice()


def test_live_payment_has_external_checkout_and_status_check() -> None:
    keyboard = payment(
        "00000000-0000-4000-8000-000000000001",
        "https://yookassa.example/checkout/1",
        "regions",
    )
    assert keyboard.inline_keyboard[0][0].url == (
        "https://yookassa.example/checkout/1"
    )
    assert keyboard.inline_keyboard[1][0].callback_data == (
        "paycheck:00000000-0000-4000-8000-000000000001"
    )
    assert keyboard.inline_keyboard[2][0].callback_data == "tier:regions"


def test_inline_keyboards_contain_only_unique_actions() -> None:
    app_labels = [button.text for row in apps().inline_keyboard for button in row]
    assert app_labels == [
        "Happ · все платформы",
        "Hiddify · все платформы",
        "« Главное меню",
    ]
    assert my_vpn(None) is not None
    vpn_keyboard = my_vpn("https://core.example/subscriptions/secret")
    assert vpn_keyboard is not None
    vpn_labels = [
        button.text for row in vpn_keyboard.inline_keyboard for button in row
    ]
    assert vpn_labels == ["📋 Скопировать подписку", "« Главное меню"]


def test_active_main_menu_contains_native_copy_button() -> None:
    keyboard = main_menu(
        subscription_url="https://core.example/subscriptions/secret"
    )
    button = keyboard.inline_keyboard[0][0]
    assert button.text == "📋 Скопировать подписку"
    assert button.copy_text is not None


def test_suspended_or_expired_customer_has_no_copy_button() -> None:
    future = (datetime.now(UTC) + timedelta(days=30)).isoformat()
    active = {
        "subscription_url": "https://core.example/subscriptions/secret",
        "entitlement_status": "active",
        "entitlement_expires_at": future,
    }
    suspended = {**active, "entitlement_status": "suspended"}
    expired = {**active, "entitlement_expires_at": "2020-01-01T00:00:00+00:00"}
    assert active_subscription_url(active) == active["subscription_url"]
    assert active_subscription_url(suspended) is None
    assert active_subscription_url(expired) is None


def test_only_configured_admin_can_open_test_checkout() -> None:
    settings = Settings(
        token="synthetic-token",  # noqa: S106
        billing_service_key="service-key",
        admin_ids=[123456789],
    )
    assert _admin(123456789, settings) is True
    assert _admin(111222333, settings) is False

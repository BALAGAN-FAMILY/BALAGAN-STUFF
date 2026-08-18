from datetime import UTC, datetime

from balagan_bot.billing_client import Plan
from balagan_bot.config import Settings
from balagan_bot.handlers import _admin, _date
from balagan_bot.keyboards import (
    apps,
    main_menu,
    my_vpn,
    plan_buttons,
    subscription_button,
)
from balagan_bot.keyboards import test_payment as payment_test_keyboard
from balagan_bot.texts import public_payment_notice


def test_tariff_buttons_use_billing_prices() -> None:
    plans = [
        Plan("m1", "1 месяц", 30, 20_000),
        Plan("m3", "3 месяца", 90, 45_000),
        Plan("m12", "12 месяцев", 365, 150_000),
    ]
    labels = [row[0].text for row in plan_buttons(plans).inline_keyboard[:3]]
    assert labels == [
        "1 месяц · 200 ₽",
        "3 месяца · 450 ₽ · −25%",
        "12 месяцев · 1500 ₽ · −38%",
    ]


def test_subscription_is_copy_button_not_public_url_button() -> None:
    keyboard = subscription_button("https://core.example/subscriptions/secret")
    button = keyboard.inline_keyboard[0][0]
    assert button.copy_text is not None
    assert button.url is None


def test_main_menu_and_expiry_format() -> None:
    labels = [button.text for row in main_menu().keyboard for button in row]
    assert "💳 Оплата" in labels
    assert "🌐 Мой VPN" in labels
    assert "📱 Инструкция" in labels
    assert "❔ FAQ" in labels
    expiry = datetime(2026, 12, 1, tzinfo=UTC).isoformat()
    assert _date(expiry) == "01.12.2026"


def test_test_payment_uses_private_callback_instead_of_public_url() -> None:
    keyboard = payment_test_keyboard("00000000-0000-4000-8000-000000000001")
    button = keyboard.inline_keyboard[0][0]
    assert button.callback_data == "testpay:00000000-0000-4000-8000-000000000001"
    assert button.url is None
    assert "только администратору" in public_payment_notice()


def test_inline_keyboards_contain_only_unique_actions() -> None:
    app_labels = [button.text for row in apps().inline_keyboard for button in row]
    assert app_labels == ["Happ · все платформы", "Hiddify · все платформы"]
    assert my_vpn(None) is None
    vpn_keyboard = my_vpn("https://core.example/subscriptions/secret")
    assert vpn_keyboard is not None
    vpn_labels = [
        button.text for row in vpn_keyboard.inline_keyboard for button in row
    ]
    assert vpn_labels == ["📋 Скопировать подписку"]


def test_only_configured_admin_can_open_test_checkout() -> None:
    settings = Settings(
        token="synthetic-token",  # noqa: S106
        billing_service_key="service-key",
        admin_ids=[610480430],
    )
    assert _admin(610480430, settings) is True
    assert _admin(111222333, settings) is False

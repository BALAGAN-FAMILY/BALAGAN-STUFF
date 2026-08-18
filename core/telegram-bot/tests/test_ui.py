from datetime import UTC, datetime

from balagan_bot.billing_client import Plan
from balagan_bot.handlers import _date
from balagan_bot.keyboards import main_menu, plan_buttons, subscription_button


def test_tariff_buttons_use_billing_prices() -> None:
    plans = [
        Plan("m1", "1 месяц", 30, 20_000),
        Plan("m3", "3 месяца", 90, 45_000),
        Plan("m12", "12 месяцев", 365, 150_000),
    ]
    labels = [row[0].text for row in plan_buttons(plans).inline_keyboard]
    assert labels == ["1 месяц · 200 ₽", "3 месяца · 450 ₽", "12 месяцев · 1500 ₽"]


def test_subscription_is_copy_button_not_public_url_button() -> None:
    keyboard = subscription_button("https://core.example/subscriptions/secret")
    button = keyboard.inline_keyboard[0][0]
    assert button.copy_text is not None
    assert button.url is None


def test_main_menu_and_expiry_format() -> None:
    labels = [button.text for row in main_menu().keyboard for button in row]
    assert "💳 Тарифы" in labels
    assert "🌐 Мой VPN" in labels
    expiry = datetime(2026, 12, 1, tzinfo=UTC).isoformat()
    assert _date(expiry) == "01.12.2026"

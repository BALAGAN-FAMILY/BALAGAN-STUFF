from __future__ import annotations

from aiogram.types import (
    CopyTextButton,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    KeyboardButton,
    ReplyKeyboardMarkup,
)

from .billing_client import Plan

_HAPP_URL = "https://happ.info/"
_HIDDIFY_URL = "https://hiddify.com/app/"


def main_menu() -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(
        keyboard=[
            [KeyboardButton(text="💳 Оплата")],
            [KeyboardButton(text="🌐 Мой VPN")],
            [
                KeyboardButton(text="📱 Инструкция"),
                KeyboardButton(text="💬 Поддержка"),
            ],
            [KeyboardButton(text="❔ FAQ")],
        ],
        resize_keyboard=True,
        input_field_placeholder="Выберите раздел",
    )


def dashboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text="💳 Оплата", callback_data="goto:buy"),
                InlineKeyboardButton(text="🌐 Мой VPN", callback_data="goto:my"),
            ],
            [InlineKeyboardButton(text="📱 Инструкция", callback_data="goto:help")],
            [
                InlineKeyboardButton(text="❔ FAQ", callback_data="goto:faq"),
                InlineKeyboardButton(
                    text="💬 Поддержка", callback_data="goto:support"
                ),
            ],
        ]
    )


def plan_buttons(plans: list[Plan]) -> InlineKeyboardMarkup:
    ordered = sorted(plans, key=lambda item: item.duration_days)
    rows: list[list[InlineKeyboardButton]] = []
    for plan in ordered:
        discount = _discount(plan, ordered)
        suffix = f" · −{discount}%" if discount else ""
        rows.append(
            [
                InlineKeyboardButton(
                    text=f"{plan.display_name} · {plan.price_rubles} ₽{suffix}",
                    callback_data=f"buy:{plan.code}",
                )
            ]
        )
    rows.append(
        [InlineKeyboardButton(text="‹ Главное меню", callback_data="goto:main")]
    )
    return InlineKeyboardMarkup(inline_keyboard=rows)


def test_payment(order_id: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="🧪 Провести тестовую оплату",
                    callback_data=f"testpay:{order_id}",
                )
            ],
            [
                InlineKeyboardButton(
                    text="‹ Вернуться к тарифам", callback_data="goto:buy"
                )
            ],
        ]
    )


def unavailable_payment() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="‹ Вернуться к тарифам", callback_data="goto:buy"
                )
            ],
            [InlineKeyboardButton(text="💬 Поддержка", callback_data="goto:support")],
        ]
    )


def my_vpn(subscription_url: str | None) -> InlineKeyboardMarkup:
    rows: list[list[InlineKeyboardButton]] = []
    if subscription_url:
        rows.append(
            [
                InlineKeyboardButton(
                    text="📋 Скопировать подписку",
                    copy_text=CopyTextButton(text=subscription_url),
                )
            ]
        )
    rows.append([InlineKeyboardButton(text="💳 Тарифы", callback_data="goto:buy")])
    rows.append(
        [InlineKeyboardButton(text="📱 Инструкция", callback_data="goto:help")]
    )
    rows.append(
        [InlineKeyboardButton(text="‹ Главное меню", callback_data="goto:main")]
    )
    return InlineKeyboardMarkup(inline_keyboard=rows)


def subscription_button(url: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="📋 Скопировать подписку",
                    copy_text=CopyTextButton(text=url),
                )
            ],
            [
                InlineKeyboardButton(
                    text="📱 Как подключить", callback_data="goto:help"
                )
            ],
            [InlineKeyboardButton(text="🌐 Мой VPN", callback_data="goto:my")],
        ]
    )


def apps() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="Happ · все платформы", url=_HAPP_URL)],
            [InlineKeyboardButton(text="Hiddify · все платформы", url=_HIDDIFY_URL)],
            [InlineKeyboardButton(text="🌐 Мой VPN", callback_data="goto:my")],
            [InlineKeyboardButton(text="‹ Главное меню", callback_data="goto:main")],
        ]
    )


def back_to_main() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="‹ Главное меню", callback_data="goto:main")]
        ]
    )


def _discount(plan: Plan, plans: list[Plan]) -> int:
    base = next((item for item in plans if item.code == "m1"), None)
    if base is None or base.code == plan.code:
        return 0
    base_month = base.price_kopecks / max(base.duration_days / 30, 1)
    plan_month = plan.price_kopecks / max(plan.duration_days / 30, 1)
    return max(0, round((1 - plan_month / base_month) * 100))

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
        ]
    )


def my_vpn(subscription_url: str | None) -> InlineKeyboardMarkup | None:
    if not subscription_url:
        return None
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="📋 Скопировать подписку",
                    copy_text=CopyTextButton(text=subscription_url),
                )
            ]
        ]
    )


def subscription_button(url: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="📋 Скопировать подписку",
                    copy_text=CopyTextButton(text=url),
                )
            ],
        ]
    )


def apps() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="Happ · все платформы", url=_HAPP_URL)],
            [InlineKeyboardButton(text="Hiddify · все платформы", url=_HIDDIFY_URL)],
        ]
    )


def _discount(plan: Plan, plans: list[Plan]) -> int:
    base = next((item for item in plans if item.code == "m1"), None)
    if base is None or base.code == plan.code:
        return 0
    base_month = base.price_kopecks / max(base.duration_days / 30, 1)
    plan_month = plan.price_kopecks / max(plan.duration_days / 30, 1)
    return max(0, round((1 - plan_month / base_month) * 100))

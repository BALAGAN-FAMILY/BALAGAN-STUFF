"""Telegram keyboards for the customer UX."""
from __future__ import annotations

from aiogram.types import (
    CopyTextButton,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    KeyboardButton,
    ReplyKeyboardMarkup,
)

from app.backend_client import Plan

_ANYWHERE_IOS = "https://apps.apple.com/ru/app/anywhere-proxy/id6758235178"
_HIDDIFY_ANDROID = "https://play.google.com/store/apps/details?id=app.hiddify.com"
_HIDDIFY_WINDOWS = "https://github.com/hiddify/hiddify-app/releases/latest"
_SHADOWROCKET_MAC = "https://psv4.userapi.com/s/v1/d2/lLRQe1zkxu3Mzpgw0KKumCxcyP7c9yZl_Y3JesYmOpYzMpCpYy-p7gIhiyRaY4ePB4tU-vsXrACtlB_uVcZ2xHaGAyUmcMdfrEKcLXen4Tz60UP7BXZ-nlqlIos8tipaeUqZpvdVz9Fu/Shadowrocket_2_2_85.iso"


def _copy_button(text: str, payload: str) -> InlineKeyboardButton:
    return InlineKeyboardButton(text=text, copy_text=CopyTextButton(text=payload))


def _discount_percent_vs_base(plan: Plan, plans: list[Plan]) -> int:
    base = next((p for p in plans if p.code == "m1"), None)
    if base is None or plan.code == base.code or base.duration_days <= 0:
        return 0

    base_month = base.price_kopecks / max(base.duration_days / 30, 1)
    plan_month = plan.price_kopecks / max(plan.duration_days / 30, 1)
    if base_month <= 0:
        return 0
    return max(0, round((1 - plan_month / base_month) * 100))


def main_menu_kb() -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(
        keyboard=[
            [KeyboardButton(text="💳 Оплата")],
            [KeyboardButton(text="🌐 Мой VPN")],
            [KeyboardButton(text="📱 Инструкция"), KeyboardButton(text="💬 Поддержка")],
            [KeyboardButton(text="❔ FAQ")],
        ],
        resize_keyboard=True,
        input_field_placeholder="Выберите раздел",
    )


def dashboard_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text="💳 Оплата", callback_data="goto:buy"),
                InlineKeyboardButton(text="🌐 Мой VPN", callback_data="goto:my"),
            ],
            [InlineKeyboardButton(text="📱 Инструкция", callback_data="goto:help")],
            [InlineKeyboardButton(text="❔ FAQ", callback_data="goto:faq")],
        ]
    )


def plans_kb(plans: list[Plan]) -> InlineKeyboardMarkup:
    rows: list[list[InlineKeyboardButton]] = []
    ordered = sorted(plans, key=lambda p: p.sort_order)
    for plan in ordered:
        discount = _discount_percent_vs_base(plan, ordered)
        suffix = f"  −{discount}%" if discount > 0 else ""
        rows.append(
            [
                InlineKeyboardButton(
                    text=f"{plan.display_name} · {plan.price_rubles} ₽{suffix}",
                    callback_data=f"buy:{plan.code}",
                )
            ]
        )
    return InlineKeyboardMarkup(inline_keyboard=rows)


def payment_kb(payment_url: str, plan_code: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="Оплатить", url=payment_url)],
            [InlineKeyboardButton(text="Проверить оплату", callback_data=f"check_payment:{plan_code}")],
            [InlineKeyboardButton(text="« Тарифы", callback_data="goto:buy")],
        ]
    )


def my_actions_kb(
    subscription_url: str | None = None,
    has_subscription: bool = True,
) -> InlineKeyboardMarkup:
    rows: list[list[InlineKeyboardButton]] = []
    if subscription_url and len(subscription_url) <= 256:
        rows.append([_copy_button("Подключить", subscription_url)])
    primary_label = "💳 Продлить" if has_subscription else "💳 Купить VPN"
    rows.append([InlineKeyboardButton(text=primary_label, callback_data="goto:buy")])
    if has_subscription:
        rows.append([InlineKeyboardButton(text="Перевыпустить ссылку", callback_data="sub:reissue")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def subscription_kb(has_active: bool, subscription_url: str | None = None) -> InlineKeyboardMarkup:
    return my_actions_kb(subscription_url=subscription_url, has_subscription=has_active)


def help_apps_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text="iPhone / iPad", url=_ANYWHERE_IOS),
                InlineKeyboardButton(text="Android", url=_HIDDIFY_ANDROID),
            ],
            [
                InlineKeyboardButton(text="Windows", url=_HIDDIFY_WINDOWS),
                InlineKeyboardButton(text="macOS", url=_SHADOWROCKET_MAC),
            ],
        ]
    )


def renew_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="Продлить сейчас", callback_data="goto:buy")],
        ]
    )


def confirm_reissue_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text="Да, перевыпустить", callback_data="sub:reissue_confirm"),
                InlineKeyboardButton(text="Отмена", callback_data="goto:my"),
            ],
        ]
    )


def back_to_menu_kb() -> InlineKeyboardMarkup:
    return dashboard_kb()


def back_to_myvpn_kb(subscription_url: str | None = None) -> InlineKeyboardMarkup:
    return my_actions_kb(subscription_url=subscription_url, has_subscription=True)

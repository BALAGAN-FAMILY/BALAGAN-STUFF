"""Все клавиатуры бота."""
from aiogram.types import (
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    KeyboardButton,
    ReplyKeyboardMarkup,
)
from aiogram.utils.keyboard import InlineKeyboardBuilder

from app.backend_client import Plan


def main_menu_kb() -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(
        keyboard=[
            [KeyboardButton(text="💳 Оплата"), KeyboardButton(text="🌐 Мой VPN")],
            [KeyboardButton(text="📱 Инструкция"), KeyboardButton(text="💬 Поддержка")],
            [KeyboardButton(text="❔ FAQ")],
        ],
        resize_keyboard=True,
        persistent=True,
    )


def plans_kb(plans: list[Plan]) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    for plan in sorted(plans, key=lambda p: p.sort_order):
        builder.button(
            text=f"{plan.display_name} · {plan.price_rubles}₽",
            callback_data=f"buy:{plan.code}",
        )
    builder.button(text="« Назад", callback_data="menu:main")
    builder.adjust(1)
    return builder.as_markup()


def payment_kb(payment_url: str, plan_code: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="💳 Оплатить", url=payment_url)],
        [InlineKeyboardButton(text="✅ Проверить оплату", callback_data=f"check_payment:{plan_code}")],
        [InlineKeyboardButton(text="« Назад", callback_data="menu:plans")],
    ])


def subscription_kb(has_active: bool) -> InlineKeyboardMarkup:
    rows = []
    if has_active:
        rows.append([InlineKeyboardButton(text="📋 Получить ссылку", callback_data="sub:getlink")])
        rows.append([InlineKeyboardButton(text="🔄 Перевыпустить ссылку", callback_data="sub:reissue")])
        rows.append([InlineKeyboardButton(text="💳 Продлить", callback_data="menu:plans")])
    else:
        rows.append([InlineKeyboardButton(text="💳 Купить VPN", callback_data="menu:plans")])
    rows.append([InlineKeyboardButton(text="« Главное меню", callback_data="menu:main")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def confirm_reissue_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [
            InlineKeyboardButton(text="✅ Да, перевыпустить", callback_data="sub:reissue_confirm"),
            InlineKeyboardButton(text="❌ Отмена", callback_data="sub:getlink"),
        ],
    ])


def back_to_menu_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="« Главное меню", callback_data="menu:main")],
    ])


def back_to_myvpn_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="« Мой VPN", callback_data="menu:myvpn")],
    ])

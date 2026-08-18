from __future__ import annotations

import html
import uuid
from datetime import datetime

from aiogram import F, Router
from aiogram.filters import Command, CommandStart
from aiogram.types import CallbackQuery, Message

from . import keyboards
from .billing_client import BillingClient, BillingError
from .config import Settings

router = Router()


def _private(message: Message) -> bool:
    return message.chat.type == "private" and message.from_user is not None


@router.message(CommandStart())
async def start(message: Message, billing: BillingClient) -> None:
    if not _private(message):
        return
    user = message.from_user
    assert user is not None
    try:
        await billing.register(user.id, user.username, user.full_name)
    except BillingError:
        await message.answer("Сервис временно недоступен. Попробуйте позже.")
        return
    await message.answer(
        "Добро пожаловать в BALAGAN VPN. Выберите тариф или откройте свой VPN.",
        reply_markup=keyboards.main_menu(),
    )


@router.message(Command("plans"))
@router.message(F.text == "💳 Тарифы")
async def plans(message: Message, billing: BillingClient) -> None:
    if not _private(message):
        return
    try:
        items = await billing.plans()
    except BillingError:
        await message.answer("Не удалось загрузить тарифы. Попробуйте позже.")
        return
    await message.answer(
        "Выберите период доступа:", reply_markup=keyboards.plan_buttons(items)
    )


@router.callback_query(F.data.startswith("buy:"))
async def buy(call: CallbackQuery, billing: BillingClient) -> None:
    if call.message is None:
        return
    plan_code = (call.data or "").split(":", 1)[1]
    try:
        await billing.register(
            call.from_user.id, call.from_user.username, call.from_user.full_name
        )
        order = await billing.create_order(
            call.from_user.id,
            plan_code,
            f"telegram:{call.from_user.id}:{uuid.uuid4()}",
        )
    except BillingError:
        await call.answer("Не удалось создать оплату", show_alert=True)
        return
    await call.message.answer(
        f"Заказ на {order['amount_kopecks'] // 100} ₽ создан. "
        "После подтверждения оплаты доступ будет выдан автоматически.",
        reply_markup=keyboards.checkout_button(order["checkout_url"]),
    )
    await call.answer()


@router.message(Command("myvpn"))
@router.message(F.text == "🌐 Мой VPN")
async def my_vpn(message: Message, billing: BillingClient) -> None:
    if not _private(message):
        return
    user = message.from_user
    assert user is not None
    try:
        customer = await billing.customer(user.id)
    except BillingError:
        await message.answer("Сервис временно недоступен.")
        return
    if not customer or not customer.get("subscription_url"):
        await message.answer("Активной VPN-подписки пока нет.")
        return
    expiry = _date(customer.get("entitlement_expires_at"))
    url = customer["subscription_url"]
    await message.answer(
        f"VPN активен до <b>{expiry}</b>. Ссылка принадлежит только вам.",
        reply_markup=keyboards.subscription_button(url),
        parse_mode="HTML",
    )


@router.message(Command("support"))
@router.message(Command("paysupport"))
@router.message(F.text == "💬 Поддержка")
async def support(message: Message, settings: Settings) -> None:
    await message.answer(f"Поддержка: {html.escape(settings.support_url)}")


@router.message(Command("terms"))
async def terms(message: Message, settings: Settings) -> None:
    await message.answer(f"Условия использования: {html.escape(settings.terms_url)}")


@router.message(Command("grant"))
async def admin_grant(
    message: Message, billing: BillingClient, settings: Settings
) -> None:
    if message.from_user is None or message.from_user.id not in settings.admin_ids:
        return
    parts = (message.text or "").split()
    if len(parts) != 3:
        await message.answer("Использование: /grant telegram_id m1|m3|m12")
        return
    try:
        telegram_id = int(parts[1])
    except ValueError:
        await message.answer("telegram_id должен быть числом")
        return
    plan_code = parts[2]
    if plan_code not in {"m1", "m3", "m12"}:
        await message.answer("Неизвестный тариф")
        return
    try:
        order = await billing.admin_grant(
            telegram_id,
            plan_code,
            f"admin:{message.from_user.id}:{telegram_id}:{uuid.uuid4()}",
        )
    except BillingError:
        await message.answer("Не удалось поставить служебную выдачу в обработку")
        return
    await message.answer(f"Order {order['order_id']} принят автоматическим pipeline")


def _date(raw: str | None) -> str:
    if not raw:
        return "—"
    return datetime.fromisoformat(raw.replace("Z", "+00:00")).strftime("%d.%m.%Y")

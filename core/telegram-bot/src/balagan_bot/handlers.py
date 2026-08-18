from __future__ import annotations

import uuid
from datetime import datetime

from aiogram import F, Router
from aiogram.filters import Command, CommandStart
from aiogram.types import CallbackQuery, Message

from . import keyboards, texts
from .billing_client import BillingClient, BillingError
from .config import Settings
from .dashboard import delete_menu_message, remember, send_or_edit, show

router = Router()


def _private(message: Message) -> bool:
    return message.chat.type == "private" and message.from_user is not None


def _admin(telegram_id: int, settings: Settings) -> bool:
    return telegram_id in settings.admin_ids


async def _customer(billing: BillingClient, telegram_id: int) -> dict | None:
    try:
        return await billing.customer(telegram_id)
    except BillingError:
        return None


@router.message(CommandStart())
async def start(message: Message, billing: BillingClient) -> None:
    if not _private(message):
        return
    user = message.from_user
    assert user is not None
    try:
        await billing.register(user.id, user.username, user.full_name)
    except BillingError:
        await message.answer(texts.error_unavailable())
        return
    sent = await message.answer(texts.WELCOME, reply_markup=keyboards.main_menu())
    remember(sent, user.id)


@router.message(Command("menu"))
async def menu(message: Message, billing: BillingClient) -> None:
    if not _private(message):
        return
    user = message.from_user
    assert user is not None
    customer = await _customer(billing, user.id)
    await send_or_edit(
        message, user.id, texts.main_menu(customer), keyboards.dashboard()
    )


@router.message(Command("plans"))
@router.message(F.text.in_({"💳 Оплата", "💳 Тарифы", "Купить VPN"}))
async def plans(message: Message, billing: BillingClient) -> None:
    if not _private(message):
        return
    user = message.from_user
    assert user is not None
    if message.text and not message.text.startswith("/"):
        await delete_menu_message(message)
    try:
        items = await billing.plans()
    except BillingError:
        await send_or_edit(message, user.id, texts.error_unavailable())
        return
    await send_or_edit(
        message, user.id, texts.choose_plan(), keyboards.plan_buttons(items)
    )


@router.callback_query(F.data == "goto:main")
async def callback_main(call: CallbackQuery, billing: BillingClient) -> None:
    if not isinstance(call.message, Message):
        return
    customer = await _customer(billing, call.from_user.id)
    await show(
        call.message,
        call.from_user.id,
        texts.main_menu(customer),
        keyboards.dashboard(),
    )
    await call.answer()


@router.callback_query(F.data == "goto:buy")
async def callback_plans(call: CallbackQuery, billing: BillingClient) -> None:
    if not isinstance(call.message, Message):
        return
    try:
        items = await billing.plans()
    except BillingError:
        await call.answer(texts.error_unavailable(), show_alert=True)
        return
    await show(
        call.message,
        call.from_user.id,
        texts.choose_plan(),
        keyboards.plan_buttons(items),
    )
    await call.answer()


@router.callback_query(F.data.startswith("buy:"))
async def buy(
    call: CallbackQuery,
    billing: BillingClient,
    settings: Settings,
) -> None:
    if not isinstance(call.message, Message):
        return
    if not _admin(call.from_user.id, settings):
        await show(
            call.message,
            call.from_user.id,
            texts.public_payment_notice(),
            keyboards.unavailable_payment(),
        )
        await call.answer("Оплата пока доступна только администратору")
        return
    plan_code = (call.data or "").split(":", 1)[1]
    try:
        items = await billing.plans()
        plan = next((item for item in items if item.code == plan_code), None)
        if plan is None:
            await call.answer("Тариф не найден", show_alert=True)
            return
        await billing.register(
            call.from_user.id, call.from_user.username, call.from_user.full_name
        )
        order = await billing.create_order(
            call.from_user.id,
            plan_code,
            f"telegram:{call.from_user.id}:{uuid.uuid4()}",
        )
    except BillingError:
        await call.answer("Не удалось создать тестовый заказ", show_alert=True)
        return
    await show(
        call.message,
        call.from_user.id,
        texts.test_payment(plan),
        keyboards.test_payment(order["order_id"]),
    )
    await call.answer()


@router.callback_query(F.data.startswith("testpay:"))
async def confirm_test_payment(
    call: CallbackQuery,
    billing: BillingClient,
    settings: Settings,
) -> None:
    if not isinstance(call.message, Message):
        return
    if not _admin(call.from_user.id, settings):
        await call.answer("Недостаточно прав", show_alert=True)
        return
    order_id = (call.data or "").split(":", 1)[1]
    try:
        await billing.confirm_test_payment(call.from_user.id, order_id)
    except BillingError:
        await call.answer("Не удалось подтвердить тестовую оплату", show_alert=True)
        return
    await show(
        call.message,
        call.from_user.id,
        texts.payment_accepted(),
        keyboards.my_vpn(None),
    )
    await call.answer("Тестовая оплата подтверждена")


@router.message(Command("myvpn"))
@router.message(F.text == "🌐 Мой VPN")
async def my_vpn(message: Message, billing: BillingClient) -> None:
    if not _private(message):
        return
    user = message.from_user
    assert user is not None
    if message.text and not message.text.startswith("/"):
        await delete_menu_message(message)
    customer = await _customer(billing, user.id)
    await send_or_edit(
        message,
        user.id,
        texts.my_vpn(customer),
        keyboards.my_vpn(customer.get("subscription_url") if customer else None),
    )


@router.callback_query(F.data == "goto:my")
async def callback_my_vpn(call: CallbackQuery, billing: BillingClient) -> None:
    if not isinstance(call.message, Message):
        return
    customer = await _customer(billing, call.from_user.id)
    await show(
        call.message,
        call.from_user.id,
        texts.my_vpn(customer),
        keyboards.my_vpn(customer.get("subscription_url") if customer else None),
    )
    await call.answer()


@router.message(F.text == "📱 Инструкция")
async def instructions(message: Message) -> None:
    if not _private(message):
        return
    user = message.from_user
    assert user is not None
    await delete_menu_message(message)
    await send_or_edit(message, user.id, texts.INSTRUCTIONS, keyboards.apps())


@router.callback_query(F.data == "goto:help")
async def callback_instructions(call: CallbackQuery) -> None:
    if isinstance(call.message, Message):
        await show(
            call.message, call.from_user.id, texts.INSTRUCTIONS, keyboards.apps()
        )
    await call.answer()


@router.message(F.text == "❔ FAQ")
async def faq(message: Message) -> None:
    if not _private(message):
        return
    user = message.from_user
    assert user is not None
    await delete_menu_message(message)
    await send_or_edit(message, user.id, texts.FAQ, keyboards.back_to_main())


@router.callback_query(F.data == "goto:faq")
async def callback_faq(call: CallbackQuery) -> None:
    if isinstance(call.message, Message):
        await show(call.message, call.from_user.id, texts.FAQ, keyboards.back_to_main())
    await call.answer()


@router.message(Command("support"))
@router.message(Command("paysupport"))
@router.message(F.text == "💬 Поддержка")
async def support(message: Message, settings: Settings) -> None:
    if not _private(message):
        return
    user = message.from_user
    assert user is not None
    if message.text and not message.text.startswith("/"):
        await delete_menu_message(message)
    await send_or_edit(
        message,
        user.id,
        texts.support(settings.support_url),
        keyboards.back_to_main(),
    )


@router.callback_query(F.data == "goto:support")
async def callback_support(call: CallbackQuery, settings: Settings) -> None:
    if isinstance(call.message, Message):
        await show(
            call.message,
            call.from_user.id,
            texts.support(settings.support_url),
            keyboards.back_to_main(),
        )
    await call.answer()


@router.message(Command("terms"))
async def terms_command(message: Message, settings: Settings) -> None:
    if not _private(message):
        return
    await message.answer(texts.terms(settings.terms_url))


@router.message(Command("grant"))
async def admin_grant(
    message: Message, billing: BillingClient, settings: Settings
) -> None:
    if message.from_user is None or not _admin(message.from_user.id, settings):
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
    await message.answer(
        "✅ Служебная выдача принята автоматическим pipeline.\n"
        f"Order: <code>{order['order_id']}</code>"
    )


def _date(raw: str | None) -> str:
    if not raw:
        return "—"
    return datetime.fromisoformat(raw.replace("Z", "+00:00")).strftime("%d.%m.%Y")

from __future__ import annotations

import html
import uuid
from datetime import datetime
from pathlib import Path

from aiogram import F, Router
from aiogram.filters import Command, CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, Message

from . import keyboards, texts
from .billing_client import BillingClient, BillingError
from .config import Settings
from .dashboard import Dashboard

router = Router()
PRICING_BANNER = Path(__file__).resolve().parent / "assets" / "pricing.png"


class AdminStates(StatesGroup):
    waiting_search = State()
    waiting_grant_target = State()
    waiting_suspend_target = State()
    waiting_reissue_target = State()
    waiting_discount_promo_create = State()
    waiting_discount_promo_edit = State()


def _start_ref_code(text: str | None) -> str | None:
    parts = (text or "").split(maxsplit=1)
    if len(parts) != 2 or not parts[1].startswith("ref_"):
        return None
    return parts[1].removeprefix("ref_") or None


def _private(message: Message) -> bool:
    return message.chat.type == "private" and message.from_user is not None


def _admin(customer: dict | None) -> bool:
    return bool(customer and customer.get("is_admin"))


async def _customer(billing: BillingClient, telegram_id: int) -> dict | None:
    try:
        return await billing.customer(telegram_id)
    except BillingError:
        return None


async def _is_admin(billing: BillingClient, telegram_id: int) -> bool:
    return _admin(await _customer(billing, telegram_id))


async def _admin_customer(
    billing: BillingClient, actor_telegram_id: int, query: str
) -> dict | None:
    return await billing.admin_customer(actor_telegram_id, query)


def _main_keyboard(customer: dict | None):
    return keyboards.main_menu(
        is_admin=_admin(customer),
        subscription_url=texts.active_subscription_url(customer),
        renewal_tier=customer.get("access_tier") if customer else None,
    )


@router.message(CommandStart())
async def start(
    message: Message,
    billing: BillingClient,
    settings: Settings,
    dashboard: Dashboard,
    state: FSMContext,
) -> None:
    if not _private(message):
        return
    user = message.from_user
    assert user is not None
    await state.clear()
    await dashboard.delete_user_message(message)
    customer = None
    try:
        await billing.register(
            user.id, user.username, user.full_name, _start_ref_code(message.text)
        )
        customer = await billing.customer(user.id)
        current = texts.main_menu(customer)
    except BillingError:
        current = texts.error_unavailable()
    await dashboard.reset(
        message,
        user.id,
        current_text=current,
        current_markup=_main_keyboard(customer),
    )


@router.message(Command("promo"))
async def promo(
    message: Message, billing: BillingClient, dashboard: Dashboard, state: FSMContext
) -> None:
    if not _private(message):
        return
    user = message.from_user
    assert user is not None
    await state.clear()
    await dashboard.delete_user_message(message)
    parts = (message.text or "").split(maxsplit=1)
    if len(parts) != 2:
        text = "Введите промокод так: <code>/promo ARTEM</code>"
    else:
        try:
            result = await billing.apply_promo(user.id, parts[1])
            lines: list[str] = []
            discount = result.get("discount")
            if discount:
                lines.append(
                    "✅ Скидка "
                    f"<b>{discount['discount_percent']}%</b> применится "
                    "к следующей покупке."
                )
            partner_status = result.get("partner_status")
            if partner_status == "applied":
                lines.append("✅ Партнёрская привязка сохранена.")
            elif partner_status == "already_attributed" and not discount:
                lines.append("Партнёр уже был закреплён ранее.")
            text = "\n\n".join(lines) or "✅ Промокод применён."
        except BillingError:
            text = "⚠️ Промокод недействителен или отключён."
    await dashboard.show_from_message(message, user.id, text, keyboards.main_only())


@router.message(Command("partner"))
async def partner(
    message: Message, billing: BillingClient, dashboard: Dashboard, state: FSMContext
) -> None:
    if not _private(message):
        return
    user = message.from_user
    assert user is not None
    await state.clear()
    await dashboard.delete_user_message(message)
    try:
        data = await billing.partner(user.id)
    except BillingError:
        data = None
    markup = keyboards.main_only()
    if data is None:
        text = "⚠️ Партнёрская программа доступна только зарегистрированным партнёрам."
    else:
        bot = await message.bot.get_me()
        bot_username = bot.username or ""
        text = texts.partner_stats(data, bot_username)
        markup = keyboards.partner_details(
            str(data["ref_code"]), data.get("promo_code"), bot_username
        )
    await dashboard.show_from_message(message, user.id, text, markup)


@router.message(Command("partner_create"))
async def admin_partner_create(
    message: Message,
    billing: BillingClient,
    settings: Settings,
    dashboard: Dashboard,
) -> None:
    if not _private(message) or not await _is_admin(billing, message.from_user.id):
        return
    parts = (message.text or "").split(maxsplit=4)
    try:
        target = parts[1]
        if target.startswith("@"):
            customer = await billing.admin_customer(message.from_user.id, target)
            if customer is None:
                raise BillingError("customer not found")
            telegram_id = int(customer["telegram_id"])
        else:
            telegram_id = int(target)
        ref_code = parts[2]
        promo_code = None if parts[3] == "-" else parts[3]
        name = parts[4]
        data = await billing.admin_create_partner(
            message.from_user.id, telegram_id, name, ref_code, promo_code
        )
        text = texts.partner_admin_item(data)
    except (IndexError, ValueError, BillingError):
        text = texts.partner_admin_help()
    await dashboard.delete_user_message(message)
    await dashboard.show_from_message(
        message, message.from_user.id, text, keyboards.admin_panel()
    )


@router.message(Command("partner_delete"))
async def admin_partner_delete(
    message: Message,
    billing: BillingClient,
    settings: Settings,
    dashboard: Dashboard,
) -> None:
    if not _private(message) or not await _is_admin(billing, message.from_user.id):
        return
    parts = (message.text or "").split(maxsplit=1)
    try:
        result = await billing.admin_delete_partner(message.from_user.id, parts[1])
        text = (
            f"✅ Партнёр удалён: <code>{html.escape(str(result['ref_code']))}</code>."
        )
    except IndexError:
        text = texts.partner_admin_help()
    except BillingError as exc:
        text = (
            "⚠️ Партнёра с приглашёнными удалить нельзя. "
            "Отключите его командой <code>/partner_toggle REF_CODE</code>."
            if exc.status_code == 409
            else texts.partner_admin_help()
        )
    await dashboard.delete_user_message(message)
    await dashboard.show_from_message(
        message, message.from_user.id, text, keyboards.admin_panel()
    )


@router.message(Command("partner_toggle"))
async def admin_partner_toggle(
    message: Message,
    billing: BillingClient,
    settings: Settings,
    dashboard: Dashboard,
) -> None:
    if not _private(message) or not await _is_admin(billing, message.from_user.id):
        return
    parts = (message.text or "").split(maxsplit=2)
    try:
        data = await billing.admin_partner(message.from_user.id, parts[1])
        if data is None:
            raise BillingError("partner not found")
        data = await billing.admin_partner_active(
            message.from_user.id, parts[1], not data["is_active"]
        )
        text = texts.partner_admin_item(data)
    except (IndexError, BillingError):
        text = texts.partner_admin_help()
    await dashboard.delete_user_message(message)
    await dashboard.show_from_message(
        message, message.from_user.id, text, keyboards.admin_panel()
    )


@router.callback_query(F.data == "admin:partners")
async def admin_partners(
    call: CallbackQuery,
    billing: BillingClient,
    settings: Settings,
    dashboard: Dashboard,
) -> None:
    if not isinstance(call.message, Message) or not await _is_admin(
        billing, call.from_user.id
    ):
        return
    try:
        items = await billing.admin_partners(call.from_user.id)
        text = texts.partner_admin_list(items)
    except BillingError:
        text = texts.error_unavailable()
    await dashboard.show_from_callback(
        call.message, call.from_user.id, text, keyboards.admin_panel()
    )
    await call.answer()


@router.message(Command("menu"))
@router.message(F.text == "🌐 Мой VPN")
async def menu(
    message: Message,
    billing: BillingClient,
    settings: Settings,
    dashboard: Dashboard,
    state: FSMContext,
) -> None:
    if not _private(message):
        return
    user = message.from_user
    assert user is not None
    await state.clear()
    await dashboard.delete_user_message(message)
    customer = await _customer(billing, user.id)
    await dashboard.show_from_message(
        message,
        user.id,
        texts.main_menu(customer),
        _main_keyboard(customer),
    )


@router.message(Command("plans"))
@router.message(F.text.in_({"💳 Оплата", "💳 Тарифы", "Купить VPN"}))
async def plans(
    message: Message,
    billing: BillingClient,
    dashboard: Dashboard,
    state: FSMContext,
) -> None:
    if not _private(message):
        return
    user = message.from_user
    assert user is not None
    await state.clear()
    await dashboard.delete_user_message(message)
    await dashboard.show_photo_from_message(
        message, user.id, texts.choose_plan(), PRICING_BANNER, keyboards.tier_buttons()
    )


@router.callback_query(F.data.in_({"goto:main", "goto:my"}))
async def callback_main(
    call: CallbackQuery,
    billing: BillingClient,
    settings: Settings,
    dashboard: Dashboard,
    state: FSMContext,
) -> None:
    if not isinstance(call.message, Message):
        return
    await state.clear()
    customer = await _customer(billing, call.from_user.id)
    await dashboard.show_from_callback(
        call.message,
        call.from_user.id,
        texts.main_menu(customer),
        _main_keyboard(customer),
    )
    await call.answer()


@router.message(Command("subscriptions"))
async def subscriptions_message(
    message: Message,
    billing: BillingClient,
    dashboard: Dashboard,
    state: FSMContext,
) -> None:
    if not _private(message):
        return
    user = message.from_user
    assert user is not None
    await state.clear()
    await dashboard.delete_user_message(message)
    try:
        items = await billing.subscriptions(user.id)
        text = texts.subscriptions_list(items)
        markup = keyboards.subscriptions(items)
    except BillingError:
        text = texts.error_unavailable()
        markup = keyboards.main_only()
    await dashboard.show_from_message(message, user.id, text, markup)


@router.callback_query(F.data == "goto:subscriptions")
@router.callback_query(F.data.startswith("renew:"))
async def callback_subscriptions(
    call: CallbackQuery, billing: BillingClient, dashboard: Dashboard
) -> None:
    if not isinstance(call.message, Message):
        return
    try:
        items = await billing.subscriptions(call.from_user.id)
        text = texts.subscriptions_list(items)
        markup = keyboards.subscriptions(items)
    except BillingError:
        text = texts.error_unavailable()
        markup = keyboards.main_only()
    await dashboard.show_from_callback(call.message, call.from_user.id, text, markup)
    await call.answer()


@router.callback_query(F.data.startswith("sub:"))
async def callback_subscription_detail(
    call: CallbackQuery, billing: BillingClient, dashboard: Dashboard
) -> None:
    if not isinstance(call.message, Message):
        return
    try:
        subscription_id = int((call.data or "").split(":", 1)[1])
        items = await billing.subscriptions(call.from_user.id)
        item = next(
            (entry for entry in items if entry["subscription_id"] == subscription_id),
            None,
        )
    except (ValueError, BillingError):
        await call.answer(texts.error_unavailable(), show_alert=True)
        return
    if item is None:
        await call.answer("Подписка не найдена", show_alert=True)
        return
    await dashboard.show_from_callback(
        call.message,
        call.from_user.id,
        texts.subscription_detail(item),
        keyboards.subscription_detail(item),
    )
    await call.answer()


@router.callback_query(F.data.startswith("renewsub:"))
async def callback_renewal_plans(
    call: CallbackQuery, billing: BillingClient, dashboard: Dashboard
) -> None:
    if not isinstance(call.message, Message):
        return
    try:
        subscription_id = int((call.data or "").split(":", 1)[1])
        items = await billing.subscriptions(call.from_user.id)
        item = next(
            (entry for entry in items if entry["subscription_id"] == subscription_id),
            None,
        )
        if item is None:
            await call.answer("Подписка не найдена", show_alert=True)
            return
        plans = await billing.renewal_plans(call.from_user.id, subscription_id)
    except (ValueError, BillingError):
        await call.answer("Продление недоступно", show_alert=True)
        return
    await dashboard.show_from_callback(
        call.message,
        call.from_user.id,
        texts.renewal_options(item),
        keyboards.renewal_plan_buttons(subscription_id, plans),
    )
    await call.answer()


@router.callback_query(F.data.startswith("resetdev:"))
async def callback_reset_subscription_devices(
    call: CallbackQuery, billing: BillingClient, dashboard: Dashboard
) -> None:
    if not isinstance(call.message, Message):
        return
    try:
        subscription_id = int((call.data or "").split(":", 1)[1])
    except ValueError:
        await call.answer("Подписка не найдена", show_alert=True)
        return
    try:
        await billing.reset_subscription_devices(call.from_user.id, subscription_id)
    except BillingError:
        await call.answer("Сброс недоступен. Попробуйте позже.", show_alert=True)
        return
    try:
        items = await billing.subscriptions(call.from_user.id)
    except BillingError:
        await call.answer(
            "Список устройств сброшен. Обновите карточку подписки.",
            show_alert=True,
        )
        return
    item = next(
        (entry for entry in items if entry["subscription_id"] == subscription_id),
        None,
    )
    if item is None:
        await call.answer("Подписка не найдена", show_alert=True)
        return
    await dashboard.show_from_callback(
        call.message,
        call.from_user.id,
        texts.subscription_detail(item),
        keyboards.subscription_detail(item),
    )
    await call.answer("Список устройств сброшен")


@router.callback_query(F.data == "goto:buy")
async def callback_plans(
    call: CallbackQuery,
    billing: BillingClient,
    dashboard: Dashboard,
) -> None:
    if not isinstance(call.message, Message):
        return
    await dashboard.show_photo_from_callback(
        call.message,
        call.from_user.id,
        texts.choose_plan(),
        PRICING_BANNER,
        keyboards.tier_buttons(),
    )
    await call.answer()


@router.callback_query(F.data.startswith("tier:"))
async def callback_tier_plans(
    call: CallbackQuery,
    billing: BillingClient,
    dashboard: Dashboard,
) -> None:
    if not isinstance(call.message, Message):
        return
    callback_data = call.data or ""
    access_tier = callback_data.split(":", 1)[1]
    if access_tier not in {"standard", "regions"}:
        await call.answer("Тариф не найден", show_alert=True)
        return
    try:
        items = await billing.plans(call.from_user.id)
    except BillingError:
        await call.answer(texts.error_unavailable(), show_alert=True)
        return
    if not any(item.access_tier == access_tier for item in items):
        await call.answer("Тариф временно недоступен", show_alert=True)
        return
    await dashboard.show_photo_from_callback(
        call.message,
        call.from_user.id,
        texts.choose_duration(access_tier),
        PRICING_BANNER,
        keyboards.plan_buttons(
            items,
            access_tier=access_tier,
        ),
    )
    await call.answer()


@router.callback_query(F.data.startswith("buy:"))
async def buy(
    call: CallbackQuery,
    billing: BillingClient,
    dashboard: Dashboard,
) -> None:
    if not isinstance(call.message, Message):
        return
    plan_code = (call.data or "").split(":", 1)[1]
    try:
        items = await billing.plans(call.from_user.id)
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
        await call.answer("Не удалось создать платёж", show_alert=True)
        return
    checkout_url = order.get("checkout_url")
    if not checkout_url:
        await call.answer("Платёжная ссылка не получена", show_alert=True)
        return
    await dashboard.show_from_callback(
        call.message,
        call.from_user.id,
        texts.payment(plan, order),
        keyboards.payment(order["order_id"], checkout_url, plan.access_tier),
    )
    await call.answer()


@router.callback_query(F.data.startswith("renewbuy:"))
async def buy_renewal(
    call: CallbackQuery, billing: BillingClient, dashboard: Dashboard
) -> None:
    if not isinstance(call.message, Message):
        return
    parts = (call.data or "").split(":")
    if len(parts) != 3:
        await call.answer("Некорректная подписка", show_alert=True)
        return
    try:
        subscription_id = int(parts[1])
        plans = await billing.renewal_plans(call.from_user.id, subscription_id)
        plan = next((item for item in plans if item.code == parts[2]), None)
        if plan is None:
            await call.answer("Тариф продления не найден", show_alert=True)
            return
        order = await billing.create_renewal_order(
            call.from_user.id,
            subscription_id,
            plan.code,
            f"telegram-renew:{call.from_user.id}:{uuid.uuid4()}",
        )
    except (ValueError, BillingError):
        await call.answer("Не удалось создать продление", show_alert=True)
        return
    checkout_url = order.get("checkout_url")
    if not checkout_url:
        await call.answer("Платёжная ссылка не получена", show_alert=True)
        return
    await dashboard.show_from_callback(
        call.message,
        call.from_user.id,
        texts.payment(plan, order),
        keyboards.payment(
            order["order_id"], checkout_url, subscription_id=subscription_id
        ),
    )
    await call.answer()


@router.callback_query(F.data.startswith("paycheck:"))
async def check_payment(
    call: CallbackQuery,
    billing: BillingClient,
    dashboard: Dashboard,
) -> None:
    if not isinstance(call.message, Message):
        return
    order_id = (call.data or "").split(":", 1)[1]
    try:
        order = await billing.order(order_id)
    except BillingError:
        await call.answer("Не удалось проверить платёж", show_alert=True)
        return
    status = order.get("status")
    checkout_url = order.get("checkout_url")
    markup = keyboards.main_only()
    if status == "pending" and checkout_url:
        markup = keyboards.payment(
            order_id,
            checkout_url,
            order.get("access_tier"),
            subscription_id=order.get("subscription_id")
            if order.get("operation") == "renew"
            else None,
        )
    await dashboard.show_from_callback(
        call.message,
        call.from_user.id,
        texts.payment_status(order),
        markup,
    )
    await call.answer("Статус обновлён")


@router.callback_query(F.data.startswith("testpay:"))
async def confirm_test_payment(
    call: CallbackQuery,
    billing: BillingClient,
    settings: Settings,
    dashboard: Dashboard,
) -> None:
    if not isinstance(call.message, Message):
        return
    if not await _is_admin(billing, call.from_user.id):
        await call.answer("Недостаточно прав", show_alert=True)
        return
    order_id = (call.data or "").split(":", 1)[1]
    try:
        await billing.confirm_test_payment(call.from_user.id, order_id)
    except BillingError:
        await call.answer("Не удалось подтвердить тестовую оплату", show_alert=True)
        return
    await dashboard.show_from_callback(
        call.message,
        call.from_user.id,
        texts.payment_accepted(),
        keyboards.main_only(),
    )
    await call.answer("Тестовая оплата подтверждена")


@router.message(Command("help"))
@router.message(F.text == "📱 Инструкция")
async def instructions(
    message: Message,
    billing: BillingClient,
    dashboard: Dashboard,
    state: FSMContext,
) -> None:
    if not _private(message):
        return
    user = message.from_user
    assert user is not None
    await state.clear()
    await dashboard.delete_user_message(message)
    customer = await _customer(billing, user.id)
    await dashboard.show_from_message(
        message,
        user.id,
        texts.INSTRUCTIONS,
        keyboards.apps(texts.active_subscription_url(customer)),
    )


@router.callback_query(F.data == "goto:help")
async def callback_instructions(
    call: CallbackQuery, billing: BillingClient, dashboard: Dashboard
) -> None:
    if isinstance(call.message, Message):
        customer = await _customer(billing, call.from_user.id)
        await dashboard.show_from_callback(
            call.message,
            call.from_user.id,
            texts.INSTRUCTIONS,
            keyboards.apps(texts.active_subscription_url(customer)),
        )
    await call.answer()


@router.message(F.text == "❔ FAQ")
async def faq(message: Message, dashboard: Dashboard, state: FSMContext) -> None:
    if not _private(message):
        return
    user = message.from_user
    assert user is not None
    await state.clear()
    await dashboard.delete_user_message(message)
    await dashboard.show_from_message(
        message, user.id, texts.FAQ, keyboards.main_only()
    )


@router.callback_query(F.data == "goto:faq")
async def callback_faq(call: CallbackQuery, dashboard: Dashboard) -> None:
    if isinstance(call.message, Message):
        await dashboard.show_from_callback(
            call.message, call.from_user.id, texts.FAQ, keyboards.main_only()
        )
    await call.answer()


@router.message(Command("support"))
@router.message(Command("paysupport"))
@router.message(F.text == "💬 Поддержка")
async def support(
    message: Message,
    settings: Settings,
    dashboard: Dashboard,
    state: FSMContext,
) -> None:
    if not _private(message):
        return
    user = message.from_user
    assert user is not None
    await state.clear()
    await dashboard.delete_user_message(message)
    await dashboard.show_from_message(
        message,
        user.id,
        texts.support(settings.support_url),
        keyboards.main_only(),
    )


@router.callback_query(F.data == "goto:support")
async def callback_support(
    call: CallbackQuery, settings: Settings, dashboard: Dashboard
) -> None:
    if isinstance(call.message, Message):
        await dashboard.show_from_callback(
            call.message,
            call.from_user.id,
            texts.support(settings.support_url),
            keyboards.main_only(),
        )
    await call.answer()


@router.message(Command("terms"))
async def terms_command(
    message: Message,
    settings: Settings,
    dashboard: Dashboard,
    state: FSMContext,
) -> None:
    if not _private(message):
        return
    user = message.from_user
    assert user is not None
    await state.clear()
    await dashboard.delete_user_message(message)
    await dashboard.show_from_message(
        message, user.id, texts.terms(settings.terms_url), keyboards.main_only()
    )


@router.message(Command("admin"))
@router.message(F.text == "🛠 Админ")
async def admin_menu_message(
    message: Message,
    billing: BillingClient,
    settings: Settings,
    dashboard: Dashboard,
    state: FSMContext,
) -> None:
    if not _private(message):
        return
    user = message.from_user
    assert user is not None
    await dashboard.delete_user_message(message)
    await state.clear()
    if not await _is_admin(billing, user.id):
        await dashboard.show_from_message(
            message, user.id, "⛔ Доступ запрещён.", keyboards.main_only()
        )
        return
    await dashboard.show_from_message(
        message, user.id, texts.admin_menu(), keyboards.admin_panel()
    )


@router.callback_query(F.data == "admin:menu")
async def admin_menu_callback(
    call: CallbackQuery,
    billing: BillingClient,
    settings: Settings,
    dashboard: Dashboard,
    state: FSMContext,
) -> None:
    if not isinstance(call.message, Message):
        return
    await state.clear()
    if not await _is_admin(billing, call.from_user.id):
        await call.answer("Недостаточно прав", show_alert=True)
        return
    await dashboard.show_from_callback(
        call.message, call.from_user.id, texts.admin_menu(), keyboards.admin_panel()
    )
    await call.answer()


@router.callback_query(F.data == "admin:stats")
async def admin_stats(
    call: CallbackQuery,
    billing: BillingClient,
    settings: Settings,
    dashboard: Dashboard,
) -> None:
    if not isinstance(call.message, Message):
        return
    if not await _is_admin(billing, call.from_user.id):
        await call.answer("Недостаточно прав", show_alert=True)
        return
    try:
        data = await billing.admin_stats(call.from_user.id)
    except BillingError:
        await call.answer(texts.error_unavailable(), show_alert=True)
        return
    await dashboard.show_from_callback(
        call.message,
        call.from_user.id,
        texts.admin_stats(data),
        keyboards.admin_panel(),
    )
    await call.answer()


@router.callback_query(F.data.in_({"admin:refresh:admins", "admin:refresh:all"}))
async def admin_refresh_start(
    call: CallbackQuery,
    billing: BillingClient,
    dashboard: Dashboard,
) -> None:
    if not isinstance(call.message, Message) or call.message.chat.type != "private":
        return
    if not await _is_admin(billing, call.from_user.id):
        await call.answer("Недостаточно прав", show_alert=True)
        return
    scope = (call.data or "").rsplit(":", 1)[1]
    await dashboard.show_from_callback(
        call.message,
        call.from_user.id,
        texts.admin_refresh_confirmation(scope),
        keyboards.admin_refresh_confirmation(scope),
    )
    await call.answer()


@router.callback_query(
    F.data.in_({"admin:refresh_confirm:admins", "admin:refresh_confirm:all"})
)
async def admin_refresh_confirm(
    call: CallbackQuery,
    billing: BillingClient,
    dashboard: Dashboard,
) -> None:
    if not isinstance(call.message, Message) or call.message.chat.type != "private":
        return
    if not await _is_admin(billing, call.from_user.id):
        await call.answer("Недостаточно прав", show_alert=True)
        return
    scope = (call.data or "").rsplit(":", 1)[1]
    await call.answer("Запускаю обновление")
    try:
        job = await billing.admin_create_refresh_job(call.from_user.id, scope)
    except BillingError as exc:
        message = (
            "⚠️ Другое обновление уже выполняется. Дождитесь его окончания."
            if exc.status_code == 409
            else texts.error_unavailable()
        )
        await dashboard.show_from_callback(
            call.message, call.from_user.id, message, keyboards.admin_panel()
        )
        return
    await dashboard.show_from_callback(
        call.message,
        call.from_user.id,
        texts.admin_refresh_progress(job),
        keyboards.admin_refresh_status(int(job["job_id"])),
    )


@router.callback_query(F.data.startswith("admin:refresh_status:"))
async def admin_refresh_status(
    call: CallbackQuery,
    billing: BillingClient,
    dashboard: Dashboard,
) -> None:
    if not isinstance(call.message, Message) or call.message.chat.type != "private":
        return
    if not await _is_admin(billing, call.from_user.id):
        await call.answer("Недостаточно прав", show_alert=True)
        return
    try:
        job_id = int((call.data or "").rsplit(":", 1)[1])
        if job_id <= 0:
            raise ValueError("invalid job id")
    except ValueError:
        await call.answer("Некорректное задание", show_alert=True)
        return
    try:
        job = await billing.admin_refresh_job_status(call.from_user.id, job_id)
    except BillingError:
        await call.answer(texts.error_unavailable(), show_alert=True)
        return
    markup = (
        keyboards.admin_panel()
        if job["status"] in {"complete", "failed"}
        else keyboards.admin_refresh_status(job_id)
    )
    await dashboard.show_from_callback(
        call.message, call.from_user.id, texts.admin_refresh_progress(job), markup
    )
    await call.answer()


async def _start_admin_input(
    call: CallbackQuery,
    billing: BillingClient,
    settings: Settings,
    dashboard: Dashboard,
    state: FSMContext,
    action: str,
    target_state: State,
) -> None:
    if not isinstance(call.message, Message):
        return
    if not await _is_admin(billing, call.from_user.id):
        await call.answer("Недостаточно прав", show_alert=True)
        return
    await state.set_state(target_state)
    await dashboard.show_from_callback(
        call.message,
        call.from_user.id,
        texts.admin_prompt(action),
        keyboards.admin_panel(),
    )
    await call.answer()


@router.callback_query(F.data == "admin:search")
async def admin_search_start(
    call: CallbackQuery,
    billing: BillingClient,
    settings: Settings,
    dashboard: Dashboard,
    state: FSMContext,
) -> None:
    await _start_admin_input(
        call,
        billing,
        settings,
        dashboard,
        state,
        "search",
        AdminStates.waiting_search,
    )


@router.message(AdminStates.waiting_search)
async def admin_search_finish(
    message: Message,
    billing: BillingClient,
    settings: Settings,
    dashboard: Dashboard,
    state: FSMContext,
) -> None:
    user = message.from_user
    if user is None:
        return
    query = message.text or ""
    await dashboard.delete_user_message(message)
    await state.clear()
    if not await _is_admin(billing, user.id):
        await dashboard.show_from_message(
            message, user.id, "⛔ Доступ запрещён.", keyboards.main_only()
        )
        return
    try:
        customer = await _admin_customer(billing, user.id, query)
    except BillingError:
        await dashboard.show_from_message(
            message, user.id, texts.error_unavailable(), keyboards.admin_panel()
        )
        return
    if customer is None:
        await dashboard.show_from_message(
            message, user.id, "⚠️ Пользователь не найден.", keyboards.admin_panel()
        )
        return
    await dashboard.show_from_message(
        message,
        user.id,
        texts.admin_customer(customer),
        keyboards.admin_customer(
            customer["telegram_id"], customer.get("subscription_url")
        ),
    )


@router.callback_query(F.data == "admin:grant")
async def admin_grant_start(
    call: CallbackQuery,
    billing: BillingClient,
    settings: Settings,
    dashboard: Dashboard,
    state: FSMContext,
) -> None:
    await _start_admin_input(
        call,
        billing,
        settings,
        dashboard,
        state,
        "grant",
        AdminStates.waiting_grant_target,
    )


@router.message(AdminStates.waiting_grant_target)
async def admin_grant_target(
    message: Message,
    billing: BillingClient,
    settings: Settings,
    dashboard: Dashboard,
    state: FSMContext,
) -> None:
    user = message.from_user
    if user is None:
        return
    query = message.text or ""
    await dashboard.delete_user_message(message)
    await state.clear()
    if not await _is_admin(billing, user.id):
        await dashboard.show_from_message(
            message, user.id, "⛔ Доступ запрещён.", keyboards.main_only()
        )
        return
    try:
        customer = await _admin_customer(billing, user.id, query)
    except BillingError:
        await dashboard.show_from_message(
            message, user.id, texts.error_unavailable(), keyboards.admin_panel()
        )
        return
    if customer is not None:
        telegram_id = customer["telegram_id"]
    else:
        telegram_id = _telegram_id(query)
        if telegram_id is None:
            await dashboard.show_from_message(
                message,
                user.id,
                "⚠️ Username не найден. Пользователь должен один раз запустить "
                "бот через /start. Для ещё не зарегистрированного пользователя "
                "можно отправить числовой Telegram ID.",
                keyboards.admin_panel(),
            )
            return
    await _show_admin_plans(message, user.id, telegram_id, billing, dashboard)


@router.callback_query(F.data.startswith("admin:grant_to:"))
async def admin_grant_to(
    call: CallbackQuery,
    billing: BillingClient,
    settings: Settings,
    dashboard: Dashboard,
) -> None:
    if not isinstance(call.message, Message):
        return
    if not await _is_admin(billing, call.from_user.id):
        await call.answer("Недостаточно прав", show_alert=True)
        return
    telegram_id = _telegram_id((call.data or "").rsplit(":", 1)[1])
    if telegram_id is None:
        await call.answer("Некорректный Telegram ID", show_alert=True)
        return
    try:
        items = await billing.plans()
    except BillingError:
        await call.answer(texts.error_unavailable(), show_alert=True)
        return
    await dashboard.show_from_callback(
        call.message,
        call.from_user.id,
        "🎫 <b>Выберите тариф для служебной выдачи</b>",
        keyboards.admin_plans(telegram_id, items, uuid.uuid4().hex[:12]),
    )
    await call.answer()


@router.callback_query(F.data.startswith("admin:grant_plan:"))
async def admin_grant_plan(
    call: CallbackQuery,
    billing: BillingClient,
    settings: Settings,
    dashboard: Dashboard,
) -> None:
    if not isinstance(call.message, Message):
        return
    if not await _is_admin(billing, call.from_user.id):
        await call.answer("Недостаточно прав", show_alert=True)
        return
    parts = (call.data or "").split(":")
    if len(parts) not in {4, 5}:
        await call.answer("Некорректная команда выдачи", show_alert=True)
        return
    _, _, telegram_id_raw, plan_code, *token_parts = parts
    telegram_id = _telegram_id(telegram_id_raw)
    if telegram_id is None:
        await call.answer("Некорректный Telegram ID", show_alert=True)
        return
    grant_token = token_parts[0] if token_parts else f"legacy-{call.id}"
    try:
        order = await billing.admin_grant(
            call.from_user.id,
            telegram_id,
            plan_code,
            f"admin:{call.from_user.id}:{telegram_id}:{grant_token}",
        )
    except BillingError:
        await call.answer("Не удалось запустить выдачу", show_alert=True)
        return
    await dashboard.show_from_callback(
        call.message,
        call.from_user.id,
        texts.admin_grant_result(order),
        keyboards.admin_grant_status(order["order_id"]),
    )
    await call.answer("Выдача принята")


@router.callback_query(F.data.startswith("admin:renew_to:"))
async def admin_renew_to(
    call: CallbackQuery,
    billing: BillingClient,
    settings: Settings,
    dashboard: Dashboard,
) -> None:
    if not isinstance(call.message, Message):
        return
    if not await _is_admin(billing, call.from_user.id):
        await call.answer("Недостаточно прав", show_alert=True)
        return
    telegram_id = _telegram_id((call.data or "").rsplit(":", 1)[1])
    if telegram_id is None:
        await call.answer("Некорректный Telegram ID", show_alert=True)
        return
    try:
        customer = await _admin_customer(billing, call.from_user.id, str(telegram_id))
    except BillingError:
        await call.answer(texts.error_unavailable(), show_alert=True)
        return
    subscriptions = [
        item
        for item in (customer or {}).get("subscriptions", [])
        if item.get("status") in {"active", "expired"} and item.get("subscription_url")
    ]
    if not subscriptions:
        await call.answer("Нет подписки, которую можно продлить", show_alert=True)
        return
    await dashboard.show_from_callback(
        call.message,
        call.from_user.id,
        "🔄 <b>Выберите подписку для продления</b>",
        keyboards.admin_renew_subscriptions(telegram_id, subscriptions),
    )
    await call.answer()


@router.callback_query(F.data.startswith("admin:renew_sub:"))
async def admin_renew_subscription(
    call: CallbackQuery,
    billing: BillingClient,
    settings: Settings,
    dashboard: Dashboard,
) -> None:
    if not isinstance(call.message, Message):
        return
    if not await _is_admin(billing, call.from_user.id):
        await call.answer("Недостаточно прав", show_alert=True)
        return
    parts = (call.data or "").split(":")
    if len(parts) != 5:
        await call.answer("Некорректная команда продления", show_alert=True)
        return
    telegram_id = _telegram_id(parts[2])
    try:
        subscription_id = int(parts[3])
        access_tier = parts[4]
    except ValueError:
        await call.answer("Некорректная подписка", show_alert=True)
        return
    if telegram_id is None or access_tier not in {"standard", "regions"}:
        await call.answer("Некорректная подписка", show_alert=True)
        return
    try:
        items = await billing.renewal_plans(telegram_id, subscription_id)
    except BillingError:
        await call.answer(texts.error_unavailable(), show_alert=True)
        return
    await dashboard.show_from_callback(
        call.message,
        call.from_user.id,
        "🔄 <b>Выберите срок продления</b>",
        keyboards.admin_renew_plans(
            telegram_id,
            subscription_id,
            access_tier,
            items,
            uuid.uuid4().hex[:10],
        ),
    )
    await call.answer()


@router.callback_query(F.data.startswith("admin:renew_plan:"))
async def admin_renew_plan(
    call: CallbackQuery,
    billing: BillingClient,
    settings: Settings,
    dashboard: Dashboard,
) -> None:
    if not isinstance(call.message, Message):
        return
    if not await _is_admin(billing, call.from_user.id):
        await call.answer("Недостаточно прав", show_alert=True)
        return
    parts = (call.data or "").split(":")
    if len(parts) != 6:
        await call.answer("Некорректная команда продления", show_alert=True)
        return
    telegram_id = _telegram_id(parts[2])
    try:
        subscription_id = int(parts[3])
    except ValueError:
        await call.answer("Некорректная подписка", show_alert=True)
        return
    if telegram_id is None:
        await call.answer("Некорректный Telegram ID", show_alert=True)
        return
    try:
        order = await billing.admin_renew(
            call.from_user.id,
            telegram_id,
            subscription_id,
            parts[4],
            f"admin-renew:{call.from_user.id}:{telegram_id}:{subscription_id}:{parts[5]}",
        )
    except BillingError:
        await call.answer("Не удалось запустить продление", show_alert=True)
        return
    await dashboard.show_from_callback(
        call.message,
        call.from_user.id,
        texts.admin_grant_result(order),
        keyboards.admin_grant_status(order["order_id"]),
    )
    await call.answer("Продление принято")


@router.callback_query(F.data.startswith("admin:order:"))
async def admin_grant_status(
    call: CallbackQuery,
    billing: BillingClient,
    settings: Settings,
    dashboard: Dashboard,
) -> None:
    if not isinstance(call.message, Message):
        return
    if not await _is_admin(billing, call.from_user.id):
        await call.answer("Недостаточно прав", show_alert=True)
        return
    order_id = (call.data or "").split(":", 2)[2]
    try:
        order = await billing.order(order_id)
    except BillingError:
        await call.answer("Не удалось получить статус выдачи", show_alert=True)
        return
    await dashboard.show_from_callback(
        call.message,
        call.from_user.id,
        texts.admin_grant_result(order),
        keyboards.admin_grant_status(order_id),
    )
    await call.answer("Статус обновлён")


@router.callback_query(F.data == "admin:suspend")
async def admin_suspend_start(
    call: CallbackQuery,
    billing: BillingClient,
    settings: Settings,
    dashboard: Dashboard,
    state: FSMContext,
) -> None:
    await _start_admin_input(
        call,
        billing,
        settings,
        dashboard,
        state,
        "suspend",
        AdminStates.waiting_suspend_target,
    )


@router.message(AdminStates.waiting_suspend_target)
async def admin_suspend_target(
    message: Message,
    billing: BillingClient,
    settings: Settings,
    dashboard: Dashboard,
    state: FSMContext,
) -> None:
    user = message.from_user
    if user is None:
        return
    query = message.text or ""
    await dashboard.delete_user_message(message)
    await state.clear()
    if not await _is_admin(billing, user.id):
        await dashboard.show_from_message(
            message, user.id, "⛔ Доступ запрещён.", keyboards.main_only()
        )
        return
    try:
        customer = await _admin_customer(billing, user.id, query)
    except BillingError:
        await dashboard.show_from_message(
            message, user.id, texts.error_unavailable(), keyboards.admin_panel()
        )
        return
    if customer is None:
        await dashboard.show_from_message(
            message, user.id, "⚠️ Пользователь не найден.", keyboards.admin_panel()
        )
        return
    await dashboard.show_from_message(
        message,
        user.id,
        texts.admin_customer(customer) + "\n\n⚠️ Подтвердите остановку доступа.",
        keyboards.admin_suspend_confirmation(customer["telegram_id"]),
    )


@router.callback_query(F.data.startswith("admin:suspend_confirm:"))
async def admin_suspend_confirm(
    call: CallbackQuery,
    billing: BillingClient,
    settings: Settings,
    dashboard: Dashboard,
) -> None:
    if not isinstance(call.message, Message):
        return
    if not await _is_admin(billing, call.from_user.id):
        await call.answer("Недостаточно прав", show_alert=True)
        return
    telegram_id = _telegram_id((call.data or "").rsplit(":", 1)[1])
    if telegram_id is None:
        await call.answer("Некорректный Telegram ID", show_alert=True)
        return
    try:
        customer = await _admin_customer(billing, call.from_user.id, str(telegram_id))
    except BillingError:
        await call.answer(texts.error_unavailable(), show_alert=True)
        return
    if customer is None:
        await call.answer("Пользователь не найден", show_alert=True)
        return
    await dashboard.show_from_callback(
        call.message,
        call.from_user.id,
        texts.admin_customer(customer) + "\n\n⚠️ Подтвердите остановку доступа.",
        keyboards.admin_suspend_confirmation(telegram_id),
    )
    await call.answer()


@router.callback_query(F.data.startswith("admin:suspend_do:"))
async def admin_suspend_do(
    call: CallbackQuery,
    billing: BillingClient,
    settings: Settings,
    dashboard: Dashboard,
) -> None:
    if not isinstance(call.message, Message):
        return
    if not await _is_admin(billing, call.from_user.id):
        await call.answer("Недостаточно прав", show_alert=True)
        return
    telegram_id = _telegram_id((call.data or "").rsplit(":", 1)[1])
    if telegram_id is None:
        await call.answer("Некорректный Telegram ID", show_alert=True)
        return
    try:
        customer = await billing.admin_suspend(call.from_user.id, telegram_id)
    except BillingError:
        await call.answer("Не удалось остановить доступ", show_alert=True)
        return
    await dashboard.show_from_callback(
        call.message,
        call.from_user.id,
        "✅ <b>Доступ остановлен</b>\n\n" + texts.admin_customer(customer),
        keyboards.admin_panel(),
    )
    await call.answer("Доступ остановлен")


@router.callback_query(F.data == "admin:discounts")
async def admin_discount_promos(
    call: CallbackQuery, billing: BillingClient, dashboard: Dashboard
) -> None:
    if not isinstance(call.message, Message):
        return
    if not await _is_admin(billing, call.from_user.id):
        await call.answer("Недостаточно прав", show_alert=True)
        return
    try:
        items = await billing.admin_discount_promos(call.from_user.id)
        text = texts.discount_promo_list(items)
        markup = keyboards.admin_discount_promos(items)
    except BillingError:
        text = texts.error_unavailable()
        markup = keyboards.admin_panel()
    await dashboard.show_from_callback(call.message, call.from_user.id, text, markup)
    await call.answer()


@router.callback_query(F.data.startswith("admin:dp:"))
async def admin_discount_promo_detail(
    call: CallbackQuery, billing: BillingClient, dashboard: Dashboard
) -> None:
    if not isinstance(call.message, Message):
        return
    if not await _is_admin(billing, call.from_user.id):
        await call.answer("Недостаточно прав", show_alert=True)
        return
    try:
        promo_id = int((call.data or "").rsplit(":", 1)[1])
        promo = await billing.admin_discount_promo(call.from_user.id, promo_id)
        if promo is None:
            raise BillingError("discount promo not found")
        text = texts.discount_promo_item(promo)
        markup = keyboards.admin_discount_promo(promo)
    except (ValueError, BillingError):
        await call.answer("Промокод не найден", show_alert=True)
        return
    await dashboard.show_from_callback(call.message, call.from_user.id, text, markup)
    await call.answer()


@router.callback_query(F.data == "admin:dpc")
async def admin_discount_promo_create_start(
    call: CallbackQuery,
    billing: BillingClient,
    dashboard: Dashboard,
    state: FSMContext,
) -> None:
    if not isinstance(call.message, Message):
        return
    if not await _is_admin(billing, call.from_user.id):
        await call.answer("Недостаточно прав", show_alert=True)
        return
    await state.set_state(AdminStates.waiting_discount_promo_create)
    await dashboard.show_from_callback(
        call.message,
        call.from_user.id,
        texts.discount_promo_create_prompt(),
        keyboards.admin_discount_cancel(),
    )
    await call.answer()


@router.message(AdminStates.waiting_discount_promo_create)
async def admin_discount_promo_create_finish(
    message: Message,
    billing: BillingClient,
    dashboard: Dashboard,
    state: FSMContext,
) -> None:
    user = message.from_user
    if user is None:
        return
    await dashboard.delete_user_message(message)
    if not await _is_admin(billing, user.id):
        await state.clear()
        return
    parts = (message.text or "").split()
    try:
        if len(parts) != 4:
            raise ValueError
        promo = await billing.admin_create_discount_promo(
            user.id,
            code=parts[0],
            discount_percent=int(parts[1]),
            duration_hours=int(parts[2]),
            max_redemptions=int(parts[3]),
        )
    except (ValueError, BillingError):
        await dashboard.show_from_message(
            message,
            user.id,
            texts.discount_promo_create_prompt(error=True),
            keyboards.admin_discount_cancel(),
        )
        return
    await state.clear()
    await dashboard.show_from_message(
        message,
        user.id,
        texts.discount_promo_item(promo, created=True),
        keyboards.admin_discount_promo(promo),
    )


@router.callback_query(F.data.startswith("admin:dpe:"))
async def admin_discount_promo_edit_start(
    call: CallbackQuery,
    billing: BillingClient,
    dashboard: Dashboard,
    state: FSMContext,
) -> None:
    if not isinstance(call.message, Message):
        return
    if not await _is_admin(billing, call.from_user.id):
        await call.answer("Недостаточно прав", show_alert=True)
        return
    try:
        _, _, promo_id, field = (call.data or "").split(":", 3)
        if field not in {"discount_percent", "duration_hours", "max_redemptions"}:
            raise ValueError
        promo = await billing.admin_discount_promo(call.from_user.id, int(promo_id))
        if promo is None:
            raise ValueError
    except (ValueError, BillingError):
        await call.answer("Промокод не найден", show_alert=True)
        return
    await state.set_state(AdminStates.waiting_discount_promo_edit)
    await state.update_data(promo_id=int(promo_id), promo_field=field)
    await dashboard.show_from_callback(
        call.message,
        call.from_user.id,
        texts.discount_promo_edit_prompt(promo, field),
        keyboards.admin_discount_cancel(promo["promo_id"]),
    )
    await call.answer()


@router.message(AdminStates.waiting_discount_promo_edit)
async def admin_discount_promo_edit_finish(
    message: Message,
    billing: BillingClient,
    dashboard: Dashboard,
    state: FSMContext,
) -> None:
    user = message.from_user
    if user is None:
        return
    await dashboard.delete_user_message(message)
    if not await _is_admin(billing, user.id):
        await state.clear()
        return
    data = await state.get_data()
    try:
        value = int((message.text or "").strip())
        promo = await billing.admin_update_discount_promo(
            user.id, int(data["promo_id"]), **{str(data["promo_field"]): value}
        )
    except (ValueError, KeyError, BillingError):
        await dashboard.show_from_message(
            message,
            user.id,
            "⚠️ Значение не принято. Отправьте целое число в допустимом диапазоне.",
            keyboards.admin_discount_cancel(data.get("promo_id")),
        )
        return
    await state.clear()
    await dashboard.show_from_message(
        message,
        user.id,
        texts.discount_promo_item(promo),
        keyboards.admin_discount_promo(promo),
    )


@router.callback_query(F.data.startswith("admin:dpt:"))
async def admin_discount_promo_toggle(
    call: CallbackQuery, billing: BillingClient, dashboard: Dashboard
) -> None:
    if not isinstance(call.message, Message):
        return
    if not await _is_admin(billing, call.from_user.id):
        await call.answer("Недостаточно прав", show_alert=True)
        return
    try:
        promo_id = int((call.data or "").rsplit(":", 1)[1])
        current = await billing.admin_discount_promo(call.from_user.id, promo_id)
        if current is None:
            raise BillingError("discount promo not found")
        promo = await billing.admin_update_discount_promo(
            call.from_user.id, promo_id, is_active=not bool(current["is_active"])
        )
    except (ValueError, BillingError):
        await call.answer("Не удалось изменить промокод", show_alert=True)
        return
    await dashboard.show_from_callback(
        call.message,
        call.from_user.id,
        texts.discount_promo_item(promo),
        keyboards.admin_discount_promo(promo),
    )
    await call.answer("Статус обновлён")


@router.message(Command("grant"))
async def admin_grant_command(
    message: Message,
    billing: BillingClient,
    settings: Settings,
    dashboard: Dashboard,
) -> None:
    user = message.from_user
    if user is None or not await _is_admin(billing, user.id):
        return
    await dashboard.delete_user_message(message)
    parts = (message.text or "").split()
    if len(parts) != 3:
        await dashboard.show_from_message(
            message,
            user.id,
            "Использование: /grant telegram_id std_m1|std_m3|std_m6|"
            "reg_m1|reg_m3|reg_m6",
            keyboards.admin_panel(),
        )
        return
    target = parts[1]
    telegram_id = _telegram_id(target)
    if telegram_id is None:
        try:
            customer = await _admin_customer(billing, user.id, target)
        except BillingError:
            await dashboard.show_from_message(
                message, user.id, texts.error_unavailable(), keyboards.admin_panel()
            )
            return
        if customer is None:
            await dashboard.show_from_message(
                message,
                user.id,
                "Username не найден. Пользователь должен один раз запустить "
                "бот через /start.",
                keyboards.admin_panel(),
            )
            return
        telegram_id = customer["telegram_id"]
    plan_code = parts[2]
    if plan_code not in {
        "std_m1",
        "std_m3",
        "std_m6",
        "reg_m1",
        "reg_m3",
        "reg_m6",
    }:
        await dashboard.show_from_message(
            message, user.id, "Неизвестный тариф", keyboards.admin_panel()
        )
        return
    try:
        order = await billing.admin_grant(
            user.id,
            telegram_id,
            plan_code,
            f"admin-command:{user.id}:{message.chat.id}:{message.message_id}",
        )
    except BillingError:
        await dashboard.show_from_message(
            message,
            user.id,
            "Не удалось поставить служебную выдачу в обработку",
            keyboards.admin_panel(),
        )
        return
    await dashboard.show_from_message(
        message,
        user.id,
        texts.admin_grant_result(order),
        keyboards.admin_grant_status(order["order_id"]),
    )


async def _show_admin_plans(
    message: Message,
    actor_id: int,
    telegram_id: int,
    billing: BillingClient,
    dashboard: Dashboard,
) -> None:
    try:
        items = await billing.plans()
    except BillingError:
        await dashboard.show_from_message(
            message, actor_id, texts.error_unavailable(), keyboards.admin_panel()
        )
        return
    await dashboard.show_from_message(
        message,
        actor_id,
        "🎫 <b>Выберите тариф для служебной выдачи</b>",
        keyboards.admin_plans(telegram_id, items, uuid.uuid4().hex[:12]),
    )


@router.callback_query(F.data == "admin:overages")
async def admin_device_overages(
    call: CallbackQuery, billing: BillingClient, dashboard: Dashboard
) -> None:
    if not isinstance(call.message, Message) or not await _is_admin(
        billing, call.from_user.id
    ):
        await call.answer("Недостаточно прав", show_alert=True)
        return
    try:
        items = await billing.admin_device_overages(call.from_user.id)
    except BillingError:
        await call.answer(texts.error_unavailable(), show_alert=True)
        return
    await dashboard.show_from_callback(
        call.message,
        call.from_user.id,
        texts.admin_device_overages(items),
        keyboards.admin_panel(),
    )
    await call.answer()


@router.callback_query(F.data == "admin:reissue")
async def admin_reissue_start(
    call: CallbackQuery,
    billing: BillingClient,
    settings: Settings,
    dashboard: Dashboard,
    state: FSMContext,
) -> None:
    await _start_admin_input(
        call,
        billing,
        settings,
        dashboard,
        state,
        "reissue",
        AdminStates.waiting_reissue_target,
    )


@router.message(AdminStates.waiting_reissue_target)
async def admin_reissue_target(
    message: Message,
    billing: BillingClient,
    dashboard: Dashboard,
    state: FSMContext,
) -> None:
    if not _private(message):
        return
    actor = message.from_user.id
    query = message.text or ""
    await dashboard.delete_user_message(message)
    await state.clear()
    if not await _is_admin(billing, actor):
        await dashboard.show_from_message(
            message, actor, "⛔ Доступ запрещён.", keyboards.main_only()
        )
        return
    try:
        customer = await billing.admin_customer(actor, query)
        items = (
            await billing.subscriptions(int(customer["telegram_id"]))
            if customer
            else []
        )
    except BillingError:
        await dashboard.show_from_message(
            message, actor, texts.error_unavailable(), keyboards.admin_panel()
        )
        return
    active = [item for item in items if item.get("status") == "active"]
    if not active:
        await dashboard.show_from_message(
            message,
            actor,
            "Активных платных подписок не найдено.",
            keyboards.admin_panel(),
        )
        return
    label = html.escape(str(customer.get("username") or customer["telegram_id"]))
    await dashboard.show_from_message(
        message,
        actor,
        f"♻️ <b>Активные подписки {label}</b>\n\n"
        "Выберите одну подписку. Колонка на кнопке — занятые устройства / лимит.",
        keyboards.admin_reissue_subscriptions(int(customer["telegram_id"]), active),
    )


@router.callback_query(F.data.startswith("admin:reissue_pick:"))
async def admin_reissue_pick(
    call: CallbackQuery, billing: BillingClient, dashboard: Dashboard
) -> None:
    if not isinstance(call.message, Message) or not await _is_admin(
        billing, call.from_user.id
    ):
        await call.answer("Недостаточно прав", show_alert=True)
        return
    try:
        _, _, telegram_raw, subscription_raw = (call.data or "").split(":")
        telegram_id, subscription_id = int(telegram_raw), int(subscription_raw)
        items = await billing.subscriptions(telegram_id)
    except (ValueError, BillingError):
        await call.answer(texts.error_unavailable(), show_alert=True)
        return
    item = next(
        (
            entry
            for entry in items
            if entry["subscription_id"] == subscription_id
            and entry["status"] == "active"
        ),
        None,
    )
    if item is None:
        await call.answer("Подписка уже не активна", show_alert=True)
        return
    count = item.get("device_count")
    usage = f"{count}/{item['device_limit']}" if count is not None else "недоступно"
    overage = (
        "да"
        if item.get("device_limit_exceeded")
        else ("нет" if item.get("device_limit_exceeded") is False else "неизвестно")
    )
    await dashboard.show_from_callback(
        call.message,
        call.from_user.id,
        f"♻️ <b>Подтвердите перевыпуск</b>\n\n"
        f"Telegram ID: <code>{telegram_id}</code>\n"
        f"Подписка: <code>#{subscription_id}</code> · "
        f"{html.escape(str(item['plan_code']))}\n"
        f"Статус: активна · Устройств: {usage} · Превышение: {overage}\n"
        f"Оплачена до: {_date(item.get('expires_at'))}\n\n"
        "Новая ссылка будет отправлена клиенту после публикации конфигов. "
        "Старая ссылка затем проработает ещё 5 минут.",
        keyboards.admin_reissue_confirmation(telegram_id, subscription_id),
    )
    await call.answer()


@router.callback_query(F.data.startswith("admin:reissue_confirm:"))
async def admin_reissue_confirm(
    call: CallbackQuery, billing: BillingClient, dashboard: Dashboard
) -> None:
    if not isinstance(call.message, Message) or not await _is_admin(
        billing, call.from_user.id
    ):
        await call.answer("Недостаточно прав", show_alert=True)
        return
    try:
        _, _, telegram_raw, subscription_raw = (call.data or "").split(":")
        subscription_id = int(subscription_raw)
        result = await billing.admin_start_reissue(
            call.from_user.id, int(telegram_raw), subscription_id
        )
    except (ValueError, BillingError):
        await call.answer(
            "Не удалось начать перевыпуск; проверьте подписку", show_alert=True
        )
        return
    await dashboard.show_from_callback(
        call.message,
        call.from_user.id,
        texts.admin_reissue_status(result),
        keyboards.admin_reissue_status(subscription_id),
    )
    await call.answer("Перевыпуск принят")


@router.callback_query(F.data.startswith("admin:reissue_status:"))
async def admin_reissue_check(
    call: CallbackQuery, billing: BillingClient, dashboard: Dashboard
) -> None:
    if not isinstance(call.message, Message) or not await _is_admin(
        billing, call.from_user.id
    ):
        await call.answer("Недостаточно прав", show_alert=True)
        return
    try:
        subscription_id = int((call.data or "").rsplit(":", 1)[1])
        result = await billing.admin_reissue_status(call.from_user.id, subscription_id)
    except (ValueError, BillingError):
        await call.answer(texts.error_unavailable(), show_alert=True)
        return
    await dashboard.show_from_callback(
        call.message,
        call.from_user.id,
        texts.admin_reissue_status(result),
        keyboards.admin_reissue_status(subscription_id),
    )
    await call.answer()


@router.message()
async def fallback(
    message: Message,
    billing: BillingClient,
    settings: Settings,
    dashboard: Dashboard,
    state: FSMContext,
) -> None:
    if not _private(message):
        return
    user = message.from_user
    assert user is not None
    await state.clear()
    await dashboard.delete_user_message(message)
    customer = await _customer(billing, user.id)
    await dashboard.show_from_message(
        message,
        user.id,
        texts.main_menu(customer),
        _main_keyboard(customer),
    )


def _date(raw: str | None) -> str:
    if not raw:
        return "—"
    return datetime.fromisoformat(raw.replace("Z", "+00:00")).strftime("%d.%m.%Y")


def _telegram_id(raw: str) -> int | None:
    try:
        value = int(raw.strip())
    except ValueError:
        return None
    if value <= 0 or value > 9_007_199_254_740_991:
        return None
    return value

"""Навигация по главному меню (reply keyboard + callback меню)."""
from aiogram import F, Router
from aiogram.types import CallbackQuery, Message

from app import keyboards, texts
from app.backend_client import BackendClient, BackendUnavailableError

router = Router()

# ------------------------------------------------------------------
# Reply keyboard handlers (текстовые кнопки)
# ------------------------------------------------------------------


@router.message(F.text == "💳 Оплата")
async def menu_payment(message: Message, backend: BackendClient) -> None:
    try:
        plans = await backend.list_plans()
    except BackendUnavailableError:
        await message.answer(texts.error_backend_unavailable())
        return
    await message.answer(texts.choose_plan(), reply_markup=keyboards.plans_kb(plans), parse_mode="HTML")


@router.message(F.text == "🌐 Мой VPN")
async def menu_myvpn(message: Message, backend: BackendClient) -> None:
    if not message.from_user:
        return
    try:
        sub = await backend.get_subscription(message.from_user.id)
    except BackendUnavailableError:
        await message.answer(texts.error_backend_unavailable())
        return
    if sub and sub.is_active:
        text = texts.subscription_active(sub)
    else:
        text = texts.subscription_inactive()
    await message.answer(
        text,
        reply_markup=keyboards.subscription_kb(has_active=bool(sub and sub.is_active)),
        parse_mode="HTML",
    )


@router.message(F.text == "📱 Инструкция")
async def menu_instructions(message: Message) -> None:
    await message.answer(
        texts.instructions(),
        reply_markup=keyboards.back_to_menu_kb(),
        parse_mode="HTML",
        disable_web_page_preview=True,
    )


@router.message(F.text == "💬 Поддержка")
async def menu_support(message: Message, backend: BackendClient) -> None:
    from app.config import get_settings
    settings = get_settings()
    await message.answer(
        texts.support_text(settings.support_url),
        reply_markup=keyboards.back_to_menu_kb(),
        parse_mode="HTML",
    )


@router.message(F.text == "❔ FAQ")
async def menu_faq(message: Message) -> None:
    await message.answer(
        texts.faq(),
        reply_markup=keyboards.back_to_menu_kb(),
        parse_mode="HTML",
    )


# ------------------------------------------------------------------
# Callback-навигация
# ------------------------------------------------------------------


@router.callback_query(F.data == "menu:main")
async def cb_menu_main(call: CallbackQuery) -> None:
    await call.message.edit_text(  # type: ignore[union-attr]
        "Выбери действие:",
        reply_markup=None,
    )
    await call.answer()


@router.callback_query(F.data == "menu:plans")
async def cb_menu_plans(call: CallbackQuery, backend: BackendClient) -> None:
    try:
        plans = await backend.list_plans()
    except BackendUnavailableError:
        await call.answer(texts.error_backend_unavailable(), show_alert=True)
        return
    await call.message.edit_text(  # type: ignore[union-attr]
        texts.choose_plan(),
        reply_markup=keyboards.plans_kb(plans),
        parse_mode="HTML",
    )
    await call.answer()


@router.callback_query(F.data == "menu:myvpn")
async def cb_menu_myvpn(call: CallbackQuery, backend: BackendClient) -> None:
    if not call.from_user:
        return
    try:
        sub = await backend.get_subscription(call.from_user.id)
    except BackendUnavailableError:
        await call.answer(texts.error_backend_unavailable(), show_alert=True)
        return
    if sub and sub.is_active:
        text = texts.subscription_active(sub)
    else:
        text = texts.subscription_inactive()
    await call.message.edit_text(  # type: ignore[union-attr]
        text,
        reply_markup=keyboards.subscription_kb(has_active=bool(sub and sub.is_active)),
        parse_mode="HTML",
    )
    await call.answer()

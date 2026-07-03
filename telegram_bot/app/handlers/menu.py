"""Main menu navigation."""
from aiogram import F, Router
from aiogram.types import CallbackQuery, InlineKeyboardMarkup, Message

from app import keyboards, texts
from app.backend_client import BackendClient, BackendUnavailableError
from app.config import get_settings
from app.dashboard import delete_user_message, send_or_edit_dashboard, show_screen

router = Router()

_BUY_TEXTS = {"💳 Оплата", "Купить", "💳 Купить", "Купить VPN", "💳 Купить VPN", "💳 Продлить"}
_MY_TEXTS = {"Мой VPN", "👤 Мой VPN", "🌐 Мой VPN"}
_HELP_TEXTS = {"📱 Инструкция", "Инструкция", "📲 Как подключить"}
_SUPPORT_TEXTS = {"Поддержка", "💬 Поддержка"}
_FAQ_TEXTS = {"FAQ", "❔ FAQ"}


async def _main_menu_payload(
    backend: BackendClient,
    telegram_id: int,
) -> tuple[str, InlineKeyboardMarkup | None]:
    try:
        sub = await backend.get_subscription(telegram_id)
    except BackendUnavailableError:
        return texts.error_backend_unavailable(), None
    return texts.main_menu_text(sub), keyboards.dashboard_kb()


async def _my_vpn_payload(
    backend: BackendClient,
    telegram_id: int,
) -> tuple[str, InlineKeyboardMarkup | None]:
    try:
        sub = await backend.get_subscription(telegram_id)
        token = await backend.get_token(telegram_id) if sub and sub.is_active else None
    except BackendUnavailableError:
        return texts.error_backend_unavailable(), None

    sub_url = None
    if token:
        settings = get_settings()
        sub_url = f"{settings.sub_hub_url.rstrip('/')}/sub/{token}"
    return (
        texts.my_vpn_text(sub),
        keyboards.my_actions_kb(subscription_url=sub_url, has_subscription=bool(sub and sub.is_active)),
    )


@router.message(F.text.in_(_BUY_TEXTS))
async def menu_payment(message: Message, backend: BackendClient) -> None:
    await delete_user_message(message, _BUY_TEXTS)
    try:
        plans = await backend.list_plans()
    except BackendUnavailableError:
        await send_or_edit_dashboard(message, texts.error_backend_unavailable())
        return
    await send_or_edit_dashboard(message, texts.choose_plan(), keyboards.plans_kb(plans))


@router.message(F.text.in_(_MY_TEXTS))
async def menu_myvpn(message: Message, backend: BackendClient) -> None:
    if not message.from_user:
        return
    await delete_user_message(message, _MY_TEXTS)
    text, keyboard = await _my_vpn_payload(backend, message.from_user.id)
    await send_or_edit_dashboard(message, text, keyboard)


@router.message(F.text.in_(_HELP_TEXTS))
async def menu_instructions(message: Message) -> None:
    await delete_user_message(message, _HELP_TEXTS)
    await send_or_edit_dashboard(message, texts.instructions(), keyboards.help_apps_kb())


@router.message(F.text.in_(_SUPPORT_TEXTS))
async def menu_support(message: Message) -> None:
    await delete_user_message(message, _SUPPORT_TEXTS)
    settings = get_settings()
    await send_or_edit_dashboard(message, texts.support_text(settings.support_url))


@router.message(F.text.in_(_FAQ_TEXTS))
async def menu_faq(message: Message) -> None:
    await delete_user_message(message, _FAQ_TEXTS)
    await send_or_edit_dashboard(message, texts.faq())


@router.callback_query(F.data.in_({"menu:main", "goto:main"}))
async def cb_menu_main(call: CallbackQuery, backend: BackendClient) -> None:
    if not call.from_user or not isinstance(call.message, Message):
        return
    text, keyboard = await _main_menu_payload(backend, call.from_user.id)
    await show_screen(call.message, call.from_user.id, text, keyboard)
    await call.answer()


@router.callback_query(F.data.in_({"menu:plans", "goto:buy"}))
async def cb_menu_plans(call: CallbackQuery, backend: BackendClient) -> None:
    if not isinstance(call.message, Message):
        return
    try:
        plans = await backend.list_plans()
    except BackendUnavailableError:
        await call.answer(texts.error_backend_unavailable(), show_alert=True)
        return
    await show_screen(call.message, call.from_user.id, texts.choose_plan(), keyboards.plans_kb(plans))
    await call.answer()


@router.callback_query(F.data.in_({"menu:myvpn", "goto:my"}))
async def cb_menu_myvpn(call: CallbackQuery, backend: BackendClient) -> None:
    if not call.from_user or not isinstance(call.message, Message):
        return
    text, keyboard = await _my_vpn_payload(backend, call.from_user.id)
    await show_screen(call.message, call.from_user.id, text, keyboard)
    await call.answer()


@router.callback_query(F.data == "goto:help")
async def cb_help(call: CallbackQuery) -> None:
    if isinstance(call.message, Message):
        await show_screen(call.message, call.from_user.id, texts.instructions(), keyboards.help_apps_kb())
    await call.answer()


@router.callback_query(F.data == "goto:faq")
async def cb_faq(call: CallbackQuery) -> None:
    if isinstance(call.message, Message):
        await show_screen(call.message, call.from_user.id, texts.faq())
    await call.answer()

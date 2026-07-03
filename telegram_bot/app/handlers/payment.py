"""Оплата: выбор тарифа → Robokassa URL → проверка."""
from aiogram import F, Router
from aiogram.types import CallbackQuery, Message

from app import keyboards, texts
from app.backend_client import BackendClient, BackendError, BackendUnavailableError
from app.dashboard import show_screen

router = Router()


@router.callback_query(F.data.startswith("buy:"))
async def cb_buy(call: CallbackQuery, backend: BackendClient) -> None:
    plan_code = call.data.split(":", 1)[1]  # type: ignore[union-attr]
    if not call.from_user:
        return

    try:
        plans = await backend.list_plans()
        plan = next((p for p in plans if p.code == plan_code), None)
        if plan is None:
            await call.answer("Тариф не найден.", show_alert=True)
            return

        result = await backend.initiate_payment(
            telegram_id=call.from_user.id,
            plan_code=plan_code,
        )
    except BackendUnavailableError:
        await call.answer(texts.error_backend_unavailable(), show_alert=True)
        return
    except BackendError:
        await call.answer(texts.error_generic(), show_alert=True)
        return

    if isinstance(call.message, Message):
        await show_screen(
            call.message,
            call.from_user.id,
            texts.payment_initiated(plan, result["payment_url"]),
            keyboards.payment_kb(result["payment_url"], plan_code),
        )
    await call.answer()


@router.callback_query(F.data.startswith("check_payment:"))
async def cb_check_payment(call: CallbackQuery, backend: BackendClient) -> None:
    if not call.from_user:
        return

    try:
        sub = await backend.get_subscription(call.from_user.id)
        token = await backend.get_token(call.from_user.id) if sub and sub.is_active else None
    except BackendUnavailableError:
        await call.answer(texts.error_backend_unavailable(), show_alert=True)
        return

    if sub and sub.is_active and isinstance(call.message, Message):
        from app.config import get_settings

        settings = get_settings()
        sub_url = f"{settings.sub_hub_url.rstrip('/')}/sub/{token}" if token else None
        await show_screen(
            call.message,
            call.from_user.id,
            texts.my_vpn_text(sub),
            keyboards.my_actions_kb(subscription_url=sub_url, has_subscription=True),
        )
        await call.answer("Подписка активна")
    else:
        await call.answer(texts.payment_pending(), show_alert=True)

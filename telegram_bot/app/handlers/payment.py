"""Оплата: выбор тарифа → Robokassa URL → проверка."""
from aiogram import F, Router
from aiogram.types import CallbackQuery

from app import keyboards, texts
from app.backend_client import BackendClient, BackendError, BackendUnavailableError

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

    await call.message.edit_text(  # type: ignore[union-attr]
        texts.payment_initiated(plan, result["payment_url"]),
        reply_markup=keyboards.payment_kb(result["payment_url"], plan_code),
        parse_mode="HTML",
    )
    await call.answer()


@router.callback_query(F.data.startswith("check_payment:"))
async def cb_check_payment(call: CallbackQuery, backend: BackendClient) -> None:
    if not call.from_user:
        return

    try:
        sub = await backend.get_subscription(call.from_user.id)
    except BackendUnavailableError:
        await call.answer(texts.error_backend_unavailable(), show_alert=True)
        return

    if sub and sub.is_active:
        await call.message.edit_text(  # type: ignore[union-attr]
            texts.payment_confirmed(),
            reply_markup=keyboards.back_to_menu_kb(),
            parse_mode="HTML",
        )
    else:
        await call.answer(texts.payment_pending(), show_alert=True)

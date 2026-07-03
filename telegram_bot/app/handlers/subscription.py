"""Subscription link actions."""
from aiogram import F, Router
from aiogram.types import CallbackQuery, Message

from app import keyboards, texts
from app.backend_client import BackendClient, BackendError, BackendUnavailableError
from app.config import get_settings
from app.dashboard import show_screen

router = Router()


def _build_sub_url(token: str) -> str:
    settings = get_settings()
    return f"{settings.sub_hub_url.rstrip('/')}/sub/{token}"


@router.callback_query(F.data == "sub:getlink")
async def cb_getlink(call: CallbackQuery, backend: BackendClient) -> None:
    if not call.from_user or not isinstance(call.message, Message):
        return
    try:
        token = await backend.get_token(call.from_user.id)
    except BackendError as exc:
        if exc.status_code == 404:
            await call.answer("Подписка не найдена.", show_alert=True)
        else:
            await call.answer(texts.error_generic(), show_alert=True)
        return
    except BackendUnavailableError:
        await call.answer(texts.error_backend_unavailable(), show_alert=True)
        return

    sub_url = _build_sub_url(token)
    await show_screen(
        call.message,
        call.from_user.id,
        texts.subscription_link(sub_url),
        keyboards.my_actions_kb(subscription_url=sub_url, has_subscription=True),
    )
    await call.answer()


@router.callback_query(F.data == "sub:reissue")
async def cb_reissue_confirm_prompt(call: CallbackQuery) -> None:
    if isinstance(call.message, Message):
        await show_screen(
            call.message,
            call.from_user.id,
            texts.reissue_warning(),
            keyboards.confirm_reissue_kb(),
        )
    await call.answer()


@router.callback_query(F.data == "sub:reissue_confirm")
async def cb_reissue_confirm(call: CallbackQuery, backend: BackendClient) -> None:
    if not call.from_user or not isinstance(call.message, Message):
        return
    try:
        token = await backend.reissue_token(call.from_user.id)
    except BackendError as exc:
        if exc.status_code == 404:
            await call.answer("Пользователь не найден.", show_alert=True)
        else:
            await call.answer(texts.error_generic(), show_alert=True)
        return
    except BackendUnavailableError:
        await call.answer(texts.error_backend_unavailable(), show_alert=True)
        return

    sub_url = _build_sub_url(token)
    await show_screen(
        call.message,
        call.from_user.id,
        texts.reissue_done(sub_url),
        keyboards.my_actions_kb(subscription_url=sub_url, has_subscription=True),
    )
    await call.answer("Ссылка перевыпущена")

"""Мой VPN: получить ссылку, перевыпустить токен."""
from aiogram import F, Router
from aiogram.types import CallbackQuery

from app import keyboards, texts
from app.backend_client import BackendClient, BackendError, BackendUnavailableError
from app.config import get_settings

router = Router()


def _build_sub_url(token: str) -> str:
    settings = get_settings()
    return f"{settings.sub_hub_url.rstrip('/')}/sub/{token}"


@router.callback_query(F.data == "sub:getlink")
async def cb_getlink(call: CallbackQuery, backend: BackendClient) -> None:
    if not call.from_user:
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
    await call.message.edit_text(  # type: ignore[union-attr]
        texts.subscription_link(sub_url),
        reply_markup=keyboards.back_to_myvpn_kb(),
        parse_mode="HTML",
    )
    await call.answer()


@router.callback_query(F.data == "sub:reissue")
async def cb_reissue_confirm_prompt(call: CallbackQuery) -> None:
    await call.message.edit_text(  # type: ignore[union-attr]
        texts.reissue_warning(),
        reply_markup=keyboards.confirm_reissue_kb(),
        parse_mode="HTML",
    )
    await call.answer()


@router.callback_query(F.data == "sub:reissue_confirm")
async def cb_reissue_confirm(call: CallbackQuery, backend: BackendClient) -> None:
    if not call.from_user:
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
    await call.message.edit_text(  # type: ignore[union-attr]
        texts.reissue_done(sub_url),
        reply_markup=keyboards.back_to_myvpn_kb(),
        parse_mode="HTML",
    )
    await call.answer()

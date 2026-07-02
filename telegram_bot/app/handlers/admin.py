"""
Административные команды (только для пользователей из ADMIN_IDS).

/stats                     — статистика
/checksub {telegram_id}    — проверить подписку
/getlink {telegram_id}     — получить ссылку пользователя
/reissuelink {telegram_id} — перевыпустить ссылку
/grant {telegram_id} {days} — выдать дни подписки
/ban {telegram_id}         — заблокировать
/unban {telegram_id}       — разблокировать
"""
import logging

from aiogram import Router
from aiogram.filters import Command
from aiogram.types import Message

from app import texts
from app.backend_client import BackendClient, BackendError, BackendUnavailableError
from app.config import get_settings

logger = logging.getLogger(__name__)
router = Router()


def _is_admin(telegram_id: int) -> bool:
    return telegram_id in get_settings().admin_ids


def _parse_tg_id(text: str | None, args: str) -> int | None:
    parts = args.strip().split()
    if not parts:
        return None
    try:
        return int(parts[0])
    except ValueError:
        return None


def _require_admin(func):
    """Декоратор: отклоняет сообщение если не админ."""
    async def wrapper(message: Message, **kwargs):
        if not message.from_user or not _is_admin(message.from_user.id):
            return
        return await func(message, **kwargs)
    wrapper.__name__ = func.__name__
    return wrapper


@router.message(Command("stats"))
@_require_admin
async def cmd_stats(message: Message, backend: BackendClient) -> None:
    try:
        stats = await backend.admin_get_stats()
    except BackendUnavailableError:
        await message.answer(texts.error_backend_unavailable())
        return
    except BackendError:
        await message.answer(texts.error_generic())
        return
    await message.answer(
        texts.admin_stats(stats.user_count, stats.active_subscription_count),
        parse_mode="HTML",
    )


@router.message(Command("checksub"))
@_require_admin
async def cmd_checksub(message: Message, backend: BackendClient) -> None:
    args = message.text or ""
    tg_id = _parse_tg_id(message.text, args.removeprefix("/checksub").strip())
    if tg_id is None:
        await message.answer("Использование: /checksub {telegram_id}")
        return
    try:
        sub = await backend.get_subscription(tg_id)
    except BackendUnavailableError:
        await message.answer(texts.error_backend_unavailable())
        return
    if sub and sub.is_active:
        await message.answer(texts.admin_checksub_active(tg_id, sub), parse_mode="HTML")
    else:
        await message.answer(texts.admin_checksub_none(tg_id), parse_mode="HTML")


@router.message(Command("getlink"))
@_require_admin
async def cmd_getlink(message: Message, backend: BackendClient) -> None:
    from app.config import get_settings
    args = (message.text or "").removeprefix("/getlink").strip()
    tg_id = _parse_tg_id(None, args)
    if tg_id is None:
        await message.answer("Использование: /getlink {telegram_id}")
        return
    try:
        token = await backend.get_token(tg_id)
    except BackendError as exc:
        if exc.status_code == 404:
            await message.answer(texts.admin_user_not_found(tg_id), parse_mode="HTML")
        else:
            await message.answer(texts.error_generic())
        return
    except BackendUnavailableError:
        await message.answer(texts.error_backend_unavailable())
        return

    settings = get_settings()
    sub_url = f"{settings.sub_hub_url.rstrip('/')}/sub/{token}"
    await message.answer(texts.admin_getlink(tg_id, sub_url), parse_mode="HTML")


@router.message(Command("reissuelink"))
@_require_admin
async def cmd_reissuelink(message: Message, backend: BackendClient) -> None:
    from app.config import get_settings
    args = (message.text or "").removeprefix("/reissuelink").strip()
    tg_id = _parse_tg_id(None, args)
    if tg_id is None:
        await message.answer("Использование: /reissuelink {telegram_id}")
        return
    try:
        token = await backend.reissue_token(tg_id)
    except BackendError as exc:
        if exc.status_code == 404:
            await message.answer(texts.admin_user_not_found(tg_id), parse_mode="HTML")
        else:
            await message.answer(texts.error_generic())
        return
    except BackendUnavailableError:
        await message.answer(texts.error_backend_unavailable())
        return

    settings = get_settings()
    sub_url = f"{settings.sub_hub_url.rstrip('/')}/sub/{token}"
    await message.answer(texts.admin_getlink(tg_id, sub_url), parse_mode="HTML")


@router.message(Command("grant"))
@_require_admin
async def cmd_grant(message: Message, backend: BackendClient) -> None:
    args = (message.text or "").removeprefix("/grant").strip().split()
    if len(args) < 2:
        await message.answer("Использование: /grant {telegram_id} {days}")
        return
    try:
        tg_id = int(args[0])
        days = int(args[1])
    except ValueError:
        await message.answer("Ошибка: telegram_id и days должны быть числами.")
        return

    try:
        await backend.admin_grant_subscription(tg_id, days)
    except BackendError as exc:
        if exc.status_code == 404:
            await message.answer(texts.admin_user_not_found(tg_id), parse_mode="HTML")
        else:
            await message.answer(texts.error_generic())
        return
    except BackendUnavailableError:
        await message.answer(texts.error_backend_unavailable())
        return

    await message.answer(texts.admin_grant_ok(tg_id, days), parse_mode="HTML")


@router.message(Command("ban"))
@_require_admin
async def cmd_ban(message: Message, backend: BackendClient) -> None:
    args = (message.text or "").removeprefix("/ban").strip()
    tg_id = _parse_tg_id(None, args)
    if tg_id is None:
        await message.answer("Использование: /ban {telegram_id}")
        return
    try:
        await backend.admin_ban_user(tg_id)
    except BackendError as exc:
        if exc.status_code == 404:
            await message.answer(texts.admin_user_not_found(tg_id), parse_mode="HTML")
        else:
            await message.answer(texts.error_generic())
        return
    except BackendUnavailableError:
        await message.answer(texts.error_backend_unavailable())
        return
    await message.answer(texts.admin_ban_ok(tg_id), parse_mode="HTML")


@router.message(Command("unban"))
@_require_admin
async def cmd_unban(message: Message, backend: BackendClient) -> None:
    args = (message.text or "").removeprefix("/unban").strip()
    tg_id = _parse_tg_id(None, args)
    if tg_id is None:
        await message.answer("Использование: /unban {telegram_id}")
        return
    try:
        await backend.admin_unban_user(tg_id)
    except BackendError as exc:
        if exc.status_code == 404:
            await message.answer(texts.admin_user_not_found(tg_id), parse_mode="HTML")
        else:
            await message.answer(texts.error_generic())
        return
    except BackendUnavailableError:
        await message.answer(texts.error_backend_unavailable())
        return
    await message.answer(texts.admin_unban_ok(tg_id), parse_mode="HTML")

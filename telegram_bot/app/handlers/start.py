"""Обработчик /start."""
from aiogram import Router
from aiogram.filters import CommandStart
from aiogram.types import Message

from app import keyboards, texts
from app.backend_client import BackendClient
from app.dashboard import remember_dashboard

router = Router()


@router.message(CommandStart())
async def cmd_start(message: Message, backend: BackendClient, db_user) -> None:
    if db_user is None:
        await message.answer(texts.error_backend_unavailable())
        return

    sent = await message.answer(
        texts.welcome(message.from_user.full_name if message.from_user else None),
        reply_markup=keyboards.main_menu_kb(),
        parse_mode="HTML",
    )
    if message.from_user:
        remember_dashboard(message.chat.id, message.from_user.id, sent.message_id)

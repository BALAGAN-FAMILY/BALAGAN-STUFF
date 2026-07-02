"""Обработчик /start."""
from aiogram import Router
from aiogram.filters import CommandStart
from aiogram.types import Message

from app import keyboards, texts
from app.backend_client import BackendClient

router = Router()


@router.message(CommandStart())
async def cmd_start(message: Message, backend: BackendClient, db_user) -> None:
    if db_user is None:
        await message.answer(texts.error_backend_unavailable())
        return

    # db_user уже создан/обновлён через RegisterUserMiddleware
    if db_user.created_at == db_user.updated_at:
        text = texts.welcome(message.from_user.full_name if message.from_user else None)
    else:
        text = texts.already_registered(message.from_user.full_name if message.from_user else None)

    await message.answer(text, reply_markup=keyboards.main_menu_kb(), parse_mode="HTML")

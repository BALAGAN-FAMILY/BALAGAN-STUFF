"""Single active message helpers for the customer dashboard."""
from __future__ import annotations

import logging

from aiogram import Bot
from aiogram.exceptions import TelegramBadRequest
from aiogram.types import InlineKeyboardMarkup, Message

logger = logging.getLogger(__name__)

_dashboard_messages: dict[tuple[int, int], int] = {}


def remember_dashboard(chat_id: int, user_id: int, message_id: int) -> None:
    _dashboard_messages[(chat_id, user_id)] = message_id


async def forget_dashboard(chat_id: int, user_id: int) -> None:
    _dashboard_messages.pop((chat_id, user_id), None)


async def delete_user_message(message: Message, known_texts: set[str] | None = None) -> None:
    if known_texts is not None and message.text not in known_texts:
        return
    try:
        await message.delete()
    except TelegramBadRequest:
        logger.debug("could not delete user menu message", exc_info=True)


async def edit_dashboard(
    bot: Bot,
    chat_id: int,
    user_id: int,
    text: str,
    reply_markup: InlineKeyboardMarkup | None = None,
) -> bool:
    message_id = _dashboard_messages.get((chat_id, user_id))
    if message_id is None:
        return False

    try:
        await bot.edit_message_text(
            chat_id=chat_id,
            message_id=message_id,
            text=text,
            reply_markup=reply_markup,
        )
    except TelegramBadRequest as exc:
        if "message is not modified" in str(exc).lower():
            return True
        logger.debug("could not edit dashboard", exc_info=True)
        return False
    return True


async def send_or_edit_dashboard(
    message: Message,
    text: str,
    reply_markup: InlineKeyboardMarkup | None = None,
) -> None:
    if message.from_user is None:
        return

    edited = await edit_dashboard(
        bot=message.bot,
        chat_id=message.chat.id,
        user_id=message.from_user.id,
        text=text,
        reply_markup=reply_markup,
    )
    if edited:
        return

    sent = await message.answer(text, reply_markup=reply_markup)
    remember_dashboard(message.chat.id, message.from_user.id, sent.message_id)


async def show_screen(
    message: Message,
    user_id: int,
    text: str,
    reply_markup: InlineKeyboardMarkup | None = None,
) -> None:
    try:
        await message.edit_text(text, reply_markup=reply_markup)
        remember_dashboard(message.chat.id, user_id, message.message_id)
    except TelegramBadRequest as exc:
        if "message is not modified" in str(exc).lower():
            remember_dashboard(message.chat.id, user_id, message.message_id)
            return
        logger.debug("could not edit callback screen", exc_info=True)
        sent = await message.answer(text, reply_markup=reply_markup)
        remember_dashboard(message.chat.id, user_id, sent.message_id)

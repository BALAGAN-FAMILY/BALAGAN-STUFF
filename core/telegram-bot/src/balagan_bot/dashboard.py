from __future__ import annotations

import logging

from aiogram.exceptions import TelegramBadRequest
from aiogram.types import InlineKeyboardMarkup, Message

logger = logging.getLogger(__name__)
_messages: dict[tuple[int, int], int] = {}


def remember(message: Message, user_id: int) -> None:
    _messages[(message.chat.id, user_id)] = message.message_id


async def delete_menu_message(message: Message) -> None:
    try:
        await message.delete()
    except TelegramBadRequest:
        logger.debug("could not delete reply-menu message", exc_info=True)


async def send_or_edit(
    message: Message,
    user_id: int,
    text: str,
    reply_markup: InlineKeyboardMarkup | None = None,
) -> None:
    message_id = _messages.get((message.chat.id, user_id))
    if message_id is not None:
        try:
            await message.bot.edit_message_text(
                chat_id=message.chat.id,
                message_id=message_id,
                text=text,
                reply_markup=reply_markup,
            )
            return
        except TelegramBadRequest as exc:
            if "message is not modified" in str(exc).lower():
                return
            logger.debug("could not edit dashboard", exc_info=True)
    sent = await message.answer(text, reply_markup=reply_markup)
    remember(sent, user_id)


async def show(
    message: Message,
    user_id: int,
    text: str,
    reply_markup: InlineKeyboardMarkup | None = None,
) -> None:
    try:
        await message.edit_text(text, reply_markup=reply_markup)
        remember(message, user_id)
    except TelegramBadRequest as exc:
        if "message is not modified" in str(exc).lower():
            remember(message, user_id)
            return
        logger.debug("could not edit callback dashboard", exc_info=True)
        sent = await message.answer(text, reply_markup=reply_markup)
        remember(sent, user_id)

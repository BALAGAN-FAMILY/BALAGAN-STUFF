from __future__ import annotations

import asyncio
import logging
import sqlite3
from dataclasses import dataclass
from pathlib import Path

from aiogram import Bot
from aiogram.exceptions import TelegramBadRequest
from aiogram.types import FSInputFile, InlineKeyboardMarkup, Message

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class MessagePair:
    """Backward-compatible row for the former two-message dashboard."""

    chat_id: int
    user_id: int
    welcome_message_id: int
    current_message_id: int


class Dashboard:
    def __init__(self, database_path: str) -> None:
        self.path = Path(database_path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = asyncio.Lock()
        self._create_schema()

    async def reset(
        self,
        message: Message,
        user_id: int,
        *,
        current_text: str,
        current_markup: InlineKeyboardMarkup | None = None,
    ) -> None:
        async with self._lock:
            await self._replace_locked(
                message.bot,
                message.chat.id,
                user_id,
                current_text,
                current_markup,
            )

    async def show_from_message(
        self,
        message: Message,
        user_id: int,
        text: str,
        reply_markup: InlineKeyboardMarkup | None = None,
    ) -> None:
        async with self._lock:
            await self._replace_locked(
                message.bot, message.chat.id, user_id, text, reply_markup
            )

    async def show_from_callback(
        self,
        message: Message,
        user_id: int,
        text: str,
        reply_markup: InlineKeyboardMarkup | None = None,
    ) -> None:
        async with self._lock:
            stored = self._get(message.chat.id)
            if stored is None:
                try:
                    await message.edit_text(text, reply_markup=reply_markup)
                    self._save(
                        MessagePair(
                            chat_id=message.chat.id,
                            user_id=user_id,
                            welcome_message_id=message.message_id,
                            current_message_id=message.message_id,
                        )
                    )
                    return
                except TelegramBadRequest as exc:
                    if "message is not modified" in str(exc).lower():
                        return
                    if not (_message_missing(exc) or _message_not_text(exc)):
                        raise
            await self._show_locked(
                message.bot,
                message.chat.id,
                user_id,
                text,
                reply_markup,
            )

    async def show_photo_from_message(
        self,
        message: Message,
        user_id: int,
        caption: str,
        photo_path: Path,
        reply_markup: InlineKeyboardMarkup | None = None,
    ) -> None:
        async with self._lock:
            await self._replace_photo_locked(
                message.bot, message.chat.id, user_id, caption, photo_path, reply_markup
            )

    async def show_photo_from_callback(
        self,
        message: Message,
        user_id: int,
        caption: str,
        photo_path: Path,
        reply_markup: InlineKeyboardMarkup | None = None,
    ) -> None:
        await self.show_photo_from_message(
            message, user_id, caption, photo_path, reply_markup
        )

    async def show(
        self,
        bot: Bot,
        chat_id: int,
        user_id: int,
        text: str,
        reply_markup: InlineKeyboardMarkup | None = None,
    ) -> None:
        async with self._lock:
            await self._show_locked(bot, chat_id, user_id, text, reply_markup)

    async def delete_user_message(self, message: Message) -> None:
        try:
            await message.delete()
        except TelegramBadRequest:
            logger.debug("could not delete user message", exc_info=True)

    async def _show_locked(
        self,
        bot: Bot,
        chat_id: int,
        user_id: int,
        text: str,
        reply_markup: InlineKeyboardMarkup | None,
    ) -> None:
        stored = self._get(chat_id)
        if stored is not None:
            try:
                await bot.edit_message_text(
                    chat_id=chat_id,
                    message_id=stored.current_message_id,
                    text=text,
                    reply_markup=reply_markup,
                )
                return
            except TelegramBadRequest as exc:
                if "message is not modified" in str(exc).lower():
                    return
                if _message_not_text(exc):
                    await self._replace_locked(
                        bot, chat_id, user_id, text, reply_markup
                    )
                    return
                if not _message_missing(exc):
                    raise
        await self._send_single(bot, chat_id, user_id, text, reply_markup)

    async def _send_single(
        self,
        bot: Bot,
        chat_id: int,
        user_id: int,
        text: str,
        reply_markup: InlineKeyboardMarkup | None,
    ) -> None:
        current = await bot.send_message(chat_id, text, reply_markup=reply_markup)
        self._save(
            MessagePair(
                chat_id=chat_id,
                user_id=user_id,
                welcome_message_id=current.message_id,
                current_message_id=current.message_id,
            )
        )

    async def _replace_locked(
        self,
        bot: Bot,
        chat_id: int,
        user_id: int,
        text: str,
        reply_markup: InlineKeyboardMarkup | None,
    ) -> None:
        # A locally cleared history may leave the old message editable by Bot
        # API but invisible to the user. Incoming messages require a fresh reply.
        previous = self._get(chat_id)
        await self._send_single(bot, chat_id, user_id, text, reply_markup)
        current = self._get(chat_id)
        if previous is not None and current is not None:
            for message_id in {
                previous.welcome_message_id,
                previous.current_message_id,
            }:
                if message_id != current.current_message_id:
                    await self._delete_bot_message(bot, chat_id, message_id)

    async def _replace_photo_locked(
        self,
        bot: Bot,
        chat_id: int,
        user_id: int,
        caption: str,
        photo_path: Path,
        reply_markup: InlineKeyboardMarkup | None,
    ) -> None:
        previous = self._get(chat_id)
        current = await bot.send_photo(
            chat_id=chat_id,
            photo=FSInputFile(str(photo_path)),
            caption=caption,
            reply_markup=reply_markup,
        )
        self._save(
            MessagePair(
                chat_id=chat_id,
                user_id=user_id,
                welcome_message_id=current.message_id,
                current_message_id=current.message_id,
            )
        )
        if previous is not None:
            for message_id in {
                previous.welcome_message_id,
                previous.current_message_id,
            }:
                if message_id != current.message_id:
                    await self._delete_bot_message(bot, chat_id, message_id)

    async def _delete_bot_message(
        self, bot: Bot, chat_id: int, message_id: int
    ) -> None:
        try:
            await bot.delete_message(chat_id, message_id)
        except TelegramBadRequest:
            logger.debug("could not delete former welcome message", exc_info=True)

    def get(self, chat_id: int) -> MessagePair | None:
        return self._get(chat_id)

    def _create_schema(self) -> None:
        with sqlite3.connect(self.path) as connection:
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS message_pairs (
                    chat_id INTEGER PRIMARY KEY,
                    user_id INTEGER NOT NULL,
                    welcome_message_id INTEGER NOT NULL,
                    current_message_id INTEGER NOT NULL,
                    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
                )
                """
            )

    def _get(self, chat_id: int) -> MessagePair | None:
        with sqlite3.connect(self.path) as connection:
            row = connection.execute(
                """
                SELECT chat_id, user_id, welcome_message_id, current_message_id
                FROM message_pairs WHERE chat_id = ?
                """,
                (chat_id,),
            ).fetchone()
        return MessagePair(*row) if row is not None else None

    def _save(self, pair: MessagePair) -> None:
        with sqlite3.connect(self.path) as connection:
            connection.execute(
                """
                INSERT INTO message_pairs (
                    chat_id, user_id, welcome_message_id, current_message_id
                ) VALUES (?, ?, ?, ?)
                ON CONFLICT(chat_id) DO UPDATE SET
                    user_id = excluded.user_id,
                    welcome_message_id = excluded.welcome_message_id,
                    current_message_id = excluded.current_message_id,
                    updated_at = CURRENT_TIMESTAMP
                """,
                (
                    pair.chat_id,
                    pair.user_id,
                    pair.welcome_message_id,
                    pair.current_message_id,
                ),
            )


def _message_missing(exc: TelegramBadRequest) -> bool:
    value = str(exc).lower()
    return "message to edit not found" in value or "message not found" in value


def _message_not_text(exc: TelegramBadRequest) -> bool:
    value = str(exc).lower()
    return (
        "there is no text in the message" in value
        or "message is not a text message" in value
    )

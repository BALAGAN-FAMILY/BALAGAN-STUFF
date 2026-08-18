from __future__ import annotations

import asyncio
import logging
import sqlite3
from dataclasses import dataclass
from pathlib import Path

from aiogram import Bot
from aiogram.exceptions import TelegramBadRequest
from aiogram.types import InlineKeyboardMarkup, Message, ReplyKeyboardMarkup

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class MessagePair:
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
        welcome_text: str,
        welcome_markup: ReplyKeyboardMarkup,
        current_text: str,
        current_markup: InlineKeyboardMarkup | None = None,
    ) -> None:
        async with self._lock:
            previous = self._get(message.chat.id)
            if previous is not None:
                welcome_id = await self._ensure_welcome(
                    message.bot,
                    previous,
                    welcome_text,
                    welcome_markup,
                )
                self._save(
                    MessagePair(
                        chat_id=previous.chat_id,
                        user_id=user_id,
                        welcome_message_id=welcome_id,
                        current_message_id=previous.current_message_id,
                    )
                )
                await self._show_locked(
                    message.bot,
                    message.chat.id,
                    user_id,
                    current_text,
                    current_markup,
                )
                return
            await self._create_pair(
                message.bot,
                message.chat.id,
                user_id,
                welcome_text,
                welcome_markup,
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
        await self.show(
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
            pair = self._get(message.chat.id)
            if pair is None:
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
                        self._save(
                            MessagePair(
                                chat_id=message.chat.id,
                                user_id=user_id,
                                welcome_message_id=message.message_id,
                                current_message_id=message.message_id,
                            )
                        )
                        return
                    if not _message_missing(exc):
                        raise
                    logger.debug("could not adopt callback message", exc_info=True)
            await self._show_locked(
                message.bot,
                message.chat.id,
                user_id,
                text,
                reply_markup,
            )

    async def show(
        self,
        bot: Bot,
        chat_id: int,
        user_id: int,
        text: str,
        reply_markup: InlineKeyboardMarkup | None = None,
        *,
        welcome_text: str | None = None,
        welcome_markup: ReplyKeyboardMarkup | None = None,
    ) -> None:
        async with self._lock:
            pair = self._get(chat_id)
            if pair is None and welcome_text is not None and welcome_markup is not None:
                await self._create_pair(
                    bot,
                    chat_id,
                    user_id,
                    welcome_text,
                    welcome_markup,
                    text,
                    reply_markup,
                )
                return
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
        pair = self._get(chat_id)
        if pair is not None:
            try:
                await bot.edit_message_text(
                    chat_id=chat_id,
                    message_id=pair.current_message_id,
                    text=text,
                    reply_markup=reply_markup,
                )
                return
            except TelegramBadRequest as exc:
                if "message is not modified" in str(exc).lower():
                    return
                if not _message_missing(exc):
                    raise
                logger.debug("could not edit current message", exc_info=True)
        current = await bot.send_message(chat_id, text, reply_markup=reply_markup)
        if pair is None:
            welcome_message_id = current.message_id
        else:
            welcome_message_id = pair.welcome_message_id
        self._save(
            MessagePair(
                chat_id=chat_id,
                user_id=user_id,
                welcome_message_id=welcome_message_id,
                current_message_id=current.message_id,
            )
        )

    async def _ensure_welcome(
        self,
        bot: Bot,
        pair: MessagePair,
        text: str,
        reply_markup: ReplyKeyboardMarkup,
    ) -> int:
        if pair.welcome_message_id != pair.current_message_id:
            try:
                await bot.edit_message_text(
                    chat_id=pair.chat_id,
                    message_id=pair.welcome_message_id,
                    text=text,
                )
                return pair.welcome_message_id
            except TelegramBadRequest as exc:
                if "message is not modified" in str(exc).lower():
                    return pair.welcome_message_id
                if not _message_missing(exc):
                    raise
                logger.debug("could not edit welcome message", exc_info=True)
        welcome = await bot.send_message(
            pair.chat_id, text, reply_markup=reply_markup
        )
        return welcome.message_id

    async def _create_pair(
        self,
        bot: Bot,
        chat_id: int,
        user_id: int,
        welcome_text: str,
        welcome_markup: ReplyKeyboardMarkup,
        current_text: str,
        current_markup: InlineKeyboardMarkup | None,
    ) -> None:
        welcome = await bot.send_message(
            chat_id, welcome_text, reply_markup=welcome_markup
        )
        try:
            current = await bot.send_message(
                chat_id, current_text, reply_markup=current_markup
            )
        except Exception:
            await self._delete_bot_message(bot, chat_id, welcome.message_id)
            raise
        try:
            self._save(
                MessagePair(
                    chat_id=chat_id,
                    user_id=user_id,
                    welcome_message_id=welcome.message_id,
                    current_message_id=current.message_id,
                )
            )
        except Exception:
            await self._delete_bot_message(bot, chat_id, current.message_id)
            await self._delete_bot_message(bot, chat_id, welcome.message_id)
            raise

    async def _delete_bot_message(
        self, bot: Bot, chat_id: int, message_id: int
    ) -> None:
        try:
            await bot.delete_message(chat_id, message_id)
        except TelegramBadRequest:
            logger.debug("could not delete previous bot message", exc_info=True)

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

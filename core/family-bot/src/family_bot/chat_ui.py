from __future__ import annotations

import asyncio
import logging
import sqlite3
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

from aiogram import BaseMiddleware, Bot
from aiogram.exceptions import TelegramAPIError
from aiogram.types import CallbackQuery, Message, TelegramObject

logger = logging.getLogger(__name__)


class ChatUI:
    def __init__(self, path: str | Path = ":memory:") -> None:
        if str(path) != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(str(path))
        self.db.execute(
            "CREATE TABLE IF NOT EXISTS screens "
            "(chat_id INTEGER PRIMARY KEY, message_id INTEGER NOT NULL)"
        )
        self.db.commit()

    def close(self) -> None:
        self.db.close()

    async def delete(self, bot: Bot, chat_id: int, message_id: int) -> None:
        try:
            await bot.delete_message(chat_id, message_id)
        except TelegramAPIError:
            # Telegram can refuse old messages; keep the new screen usable.
            logger.info("Telegram declined message cleanup in chat %s", chat_id)

    async def show(self, message: Message, text: str, **kwargs: Any) -> None:
        previous = self.db.execute(
            "SELECT message_id FROM screens WHERE chat_id = ?", (message.chat.id,)
        ).fetchone()
        sent = await message.answer(text, **kwargs)
        self.db.execute(
            "INSERT INTO screens (chat_id, message_id) VALUES (?, ?) "
            "ON CONFLICT(chat_id) DO UPDATE SET message_id = excluded.message_id",
            (message.chat.id, sent.message_id),
        )
        self.db.commit()
        obsolete = {previous[0]} if previous else set()
        if message.from_user and message.from_user.is_bot:
            obsolete.add(message.message_id)
        for message_id in obsolete - {sent.message_id}:
            await self.delete(message.bot, message.chat.id, message_id)


class CleanChatMiddleware(BaseMiddleware):
    def __init__(self, ui: ChatUI, admins: frozenset[int]) -> None:
        self.ui = ui
        self.admins = admins
        self.locks: dict[int, asyncio.Lock] = {}

    async def __call__(
        self,
        handler: Callable[[TelegramObject, dict[str, Any]], Awaitable[Any]],
        event: TelegramObject,
        data: dict[str, Any],
    ) -> Any:
        message = event.message if isinstance(event, CallbackQuery) else event
        actor = event.from_user if isinstance(event, (Message, CallbackQuery)) else None
        if (
            not isinstance(message, Message)
            or message.chat.type != "private"
            or actor is None
            or actor.id not in self.admins
            or actor.id != message.chat.id
        ):
            if isinstance(event, CallbackQuery):
                await event.answer("Нет доступа", show_alert=True)
            return None
        lock = self.locks.setdefault(message.chat.id, asyncio.Lock())
        async with lock:
            try:
                return await handler(event, data)
            finally:
                if isinstance(event, Message):
                    await self.ui.delete(data["bot"], event.chat.id, event.message_id)

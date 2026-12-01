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
        self.db.execute(
            "CREATE TABLE IF NOT EXISTS rotation_notifications "
            "(chat_id INTEGER PRIMARY KEY, operation_id TEXT NOT NULL, "
            "status TEXT NOT NULL, test_ready INTEGER NOT NULL)"
        )
        self.db.commit()
        self.locks: dict[int, asyncio.Lock] = {}

    def lock(self, chat_id: int) -> asyncio.Lock:
        return self.locks.setdefault(chat_id, asyncio.Lock())

    def rotation_notified(
        self, chat_id: int, operation_id: str, status: str, test_ready: bool
    ) -> bool:
        row = self.db.execute(
            "SELECT operation_id, status, test_ready FROM rotation_notifications "
            "WHERE chat_id = ?",
            (chat_id,),
        ).fetchone()
        return row == (operation_id, status, int(test_ready))

    def mark_rotation(
        self, chat_id: int, operation_id: str, status: str, test_ready: bool
    ) -> None:
        self.db.execute(
            "INSERT INTO rotation_notifications VALUES (?, ?, ?, ?) "
            "ON CONFLICT(chat_id) DO UPDATE SET "
            "operation_id = excluded.operation_id, status = excluded.status, "
            "test_ready = excluded.test_ready",
            (chat_id, operation_id, status, int(test_ready)),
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
        obsolete = set()
        if message.from_user and message.from_user.is_bot:
            obsolete.add(message.message_id)
        await self.notify(
            message.bot, message.chat.id, text, obsolete=obsolete, **kwargs
        )

    async def notify(
        self,
        bot: Bot,
        chat_id: int,
        text: str,
        *,
        obsolete: set[int] | None = None,
        **kwargs: Any,
    ) -> None:
        previous = self.db.execute(
            "SELECT message_id FROM screens WHERE chat_id = ?", (chat_id,)
        ).fetchone()
        sent = await bot.send_message(chat_id, text, **kwargs)
        self.db.execute(
            "INSERT INTO screens (chat_id, message_id) VALUES (?, ?) "
            "ON CONFLICT(chat_id) DO UPDATE SET message_id = excluded.message_id",
            (chat_id, sent.message_id),
        )
        self.db.commit()
        obsolete = (obsolete or set()) | ({previous[0]} if previous else set())
        for message_id in obsolete - {sent.message_id}:
            await self.delete(bot, chat_id, message_id)


class CleanChatMiddleware(BaseMiddleware):
    def __init__(self, ui: ChatUI, admins: frozenset[int]) -> None:
        self.ui = ui
        self.admins = admins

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
        async with self.ui.lock(message.chat.id):
            try:
                return await handler(event, data)
            finally:
                if isinstance(event, Message):
                    await self.ui.delete(data["bot"], event.chat.id, event.message_id)

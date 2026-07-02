"""
Middleware: авторегистрация пользователя на каждый апдейт.
Вызывает POST /api/v1/users (upsert) и прикрепляет результат к данным хендлера.
"""
from typing import Any, Awaitable, Callable

from aiogram import BaseMiddleware
from aiogram.types import TelegramObject, Update

from app.backend_client import BackendClient, BackendUnavailableError


class RegisterUserMiddleware(BaseMiddleware):
    async def __call__(
        self,
        handler: Callable[[TelegramObject, dict[str, Any]], Awaitable[Any]],
        event: TelegramObject,
        data: dict[str, Any],
    ) -> Any:
        update: Update = data.get("event_update") or event

        from_user = None
        if hasattr(update, "message") and update.message and update.message.from_user:
            from_user = update.message.from_user
        elif hasattr(update, "callback_query") and update.callback_query and update.callback_query.from_user:
            from_user = update.callback_query.from_user

        if from_user and not from_user.is_bot:
            backend: BackendClient = data["backend"]
            try:
                user = await backend.upsert_user(
                    telegram_id=from_user.id,
                    username=from_user.username,
                    full_name=from_user.full_name,
                )
                data["db_user"] = user
            except BackendUnavailableError:
                data["db_user"] = None

        return await handler(event, data)

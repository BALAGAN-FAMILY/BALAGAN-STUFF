from __future__ import annotations

import asyncio
import logging
from html import escape

from aiogram import Bot, Dispatcher, F, Router
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.filters import Command, CommandObject
from aiogram.types import (
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Message,
)

from .config import Settings, get_settings
from .core_client import FamilyApiError, FamilyCoreClient


def build_router(settings: Settings, core: FamilyCoreClient) -> Router:
    router = Router()
    allowed = settings.allowed_admin_ids

    def authorized(message: Message) -> bool:
        return bool(
            message.chat.type == "private"
            and message.from_user
            and message.from_user.id in allowed
        )

    @router.message(Command("start"))
    async def start(message: Message) -> None:
        if authorized(message):
            await message.answer(
                "Family VPN: /new &lt;метка&gt;, /list, /revoke &lt;id&gt;"
            )

    @router.message(Command("new"))
    async def create(message: Message, command: CommandObject) -> None:
        if not authorized(message):
            return
        label = (command.args or "").strip()
        if not label:
            await message.answer("Укажи метку: /new mama")
            return
        try:
            item = await core.create(label)
        except FamilyApiError as exc:
            await message.answer(
                "Метка уже занята."
                if exc.status_code == 409
                else "Core недоступен. Попробуй позже."
            )
            return
        await message.answer(
            f"Создана подписка #{item['subscription_id']} · {escape(item['label'])}\n"
            f"<code>{escape(item['subscription_url'])}</code>\n"
            "Доступ на нодах и msk1 появится после синхронизации."
        )

    @router.message(Command("list"))
    async def list_items(message: Message) -> None:
        if not authorized(message):
            return
        try:
            items = await core.list()
        except FamilyApiError:
            await message.answer("Core недоступен. Попробуй позже.")
            return
        if not items:
            await message.answer("Семейных подписок пока нет.")
            return
        for item in items:
            line = (
                f"#{item['subscription_id']} · {escape(item['label'])} "
                f"({escape(item['status'])})"
            )
            if item.get("subscription_url"):
                line += f"\n<code>{escape(item['subscription_url'])}</code>"
            await message.answer(line)

    @router.message(Command("revoke"))
    async def revoke_prompt(message: Message, command: CommandObject) -> None:
        if not authorized(message):
            return
        try:
            subscription_id = int((command.args or "").strip())
            if subscription_id <= 0:
                raise ValueError
        except ValueError:
            await message.answer("Укажи ID: /revoke 123")
            return
        await message.answer(
            f"Отозвать подписку #{subscription_id}? Это отключит VPN-доступ.",
            reply_markup=InlineKeyboardMarkup(
                inline_keyboard=[
                    [
                        InlineKeyboardButton(
                            text="Подтвердить отзыв",
                            callback_data=f"family:revoke:{subscription_id}",
                        )
                    ]
                ]
            ),
        )

    @router.callback_query(F.data.startswith("family:revoke:"))
    async def revoke_confirm(call: CallbackQuery) -> None:
        if call.from_user.id not in allowed or not isinstance(call.message, Message):
            await call.answer("Нет доступа", show_alert=True)
            return
        if call.message.chat.type != "private":
            await call.answer("Только в личном чате", show_alert=True)
            return
        try:
            subscription_id = int((call.data or "").rsplit(":", 1)[1])
            item = await core.revoke(subscription_id)
        except (ValueError, FamilyApiError):
            await call.answer("Не удалось отозвать подписку", show_alert=True)
            return
        await call.message.edit_text(
            f"Подписка #{item['subscription_id']} · {escape(item['label'])} отозвана."
        )
        await call.answer()

    return router


async def main() -> None:
    logging.basicConfig(level=logging.INFO)
    settings = get_settings()
    core = FamilyCoreClient(settings.core_url, settings.core_api_key.get_secret_value())
    bot = Bot(
        settings.token.get_secret_value(),
        default=DefaultBotProperties(parse_mode=ParseMode.HTML),
    )
    dispatcher = Dispatcher()
    dispatcher.include_router(build_router(settings, core))
    try:
        await dispatcher.start_polling(bot)
    finally:
        await core.close()
        await bot.session.close()


def run() -> None:
    asyncio.run(main())

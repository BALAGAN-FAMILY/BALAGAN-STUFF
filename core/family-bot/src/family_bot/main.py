from __future__ import annotations

import asyncio
import logging
from html import escape

from aiogram import Bot, Dispatcher, F, Router
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.filters import Command, CommandObject
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import (
    CallbackQuery,
    CopyTextButton,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    KeyboardButton,
    Message,
    ReplyKeyboardMarkup,
)

from .config import Settings, get_settings
from .core_client import FamilyApiError, FamilyCoreClient

CREATE_BUTTON = "➕ Создать подписку"
LIST_BUTTON = "📋 Мои подписки"
CANCEL_BUTTON = "Отмена"


class CreateFlow(StatesGroup):
    label = State()


def menu() -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(
        keyboard=[
            [KeyboardButton(text=CREATE_BUTTON)],
            [KeyboardButton(text=LIST_BUTTON)],
        ],
        resize_keyboard=True,
    )


def subscription_buttons(
    subscription_id: int, subscription_url: str, *, allow_revoke: bool = True
) -> InlineKeyboardMarkup:
    rows = [
        [
            InlineKeyboardButton(
                text="📋 Скопировать ссылку",
                copy_text=CopyTextButton(text=subscription_url),
            )
        ]
    ]
    if allow_revoke:
        rows.append(
            [
                InlineKeyboardButton(
                    text="Отозвать", callback_data=f"family:revoke:{subscription_id}"
                )
            ]
        )
    return InlineKeyboardMarkup(inline_keyboard=rows)


def confirm_buttons(subscription_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="Да, отозвать",
                    callback_data=f"family:confirm:{subscription_id}",
                ),
                InlineKeyboardButton(
                    text="Отмена", callback_data=f"family:cancel:{subscription_id}"
                ),
            ]
        ]
    )


def build_router(settings: Settings, core: FamilyCoreClient) -> Router:
    router = Router()
    allowed = settings.allowed_admin_ids

    def authorized(message: Message) -> bool:
        return bool(
            message.chat.type == "private"
            and message.from_user
            and message.from_user.id in allowed
        )

    def authorized_callback(call: CallbackQuery) -> bool:
        return bool(
            call.from_user.id in allowed
            and isinstance(call.message, Message)
            and call.message.chat.type == "private"
        )

    async def create_item(message: Message, label: str) -> bool:
        try:
            item = await core.create(label, actor_telegram_id=message.from_user.id)
        except FamilyApiError as exc:
            await message.answer(
                "Метка уже занята. Введи другую."
                if exc.status_code == 409
                else "Core недоступен. Попробуй позже."
            )
            return False
        await message.answer(
            f"Создана подписка #{item['subscription_id']} · {escape(item['label'])}\n"
            f"<code>{escape(item['subscription_url'])}</code>\n"
            "Доступ на нодах и msk1 появится после синхронизации.",
            reply_markup=subscription_buttons(
                item["subscription_id"], item["subscription_url"], allow_revoke=False
            ),
        )
        return True

    @router.message(Command("start"))
    async def start(message: Message, state: FSMContext) -> None:
        if authorized(message):
            await state.clear()
            await message.answer("Family VPN: выбери действие.", reply_markup=menu())

    @router.message(Command("cancel"))
    @router.message(F.text == CANCEL_BUTTON)
    async def cancel(message: Message, state: FSMContext) -> None:
        if authorized(message):
            await state.clear()
            await message.answer("Отменено.", reply_markup=menu())

    @router.message(Command("new"))
    @router.message(F.text == CREATE_BUTTON)
    async def create(
        message: Message, state: FSMContext, command: CommandObject | None = None
    ) -> None:
        if not authorized(message):
            return
        label = (command.args or "").strip() if command else ""
        if label:
            await state.clear()
            await create_item(message, label)
            return
        await state.set_state(CreateFlow.label)
        await message.answer(
            "Напиши имя или метку родственника, например mama. Для отмены: /cancel."
        )

    @router.message(Command("list"))
    @router.message(F.text == LIST_BUTTON)
    async def list_items(message: Message, state: FSMContext) -> None:
        if not authorized(message):
            return
        await state.clear()
        try:
            items = await core.list(actor_telegram_id=message.from_user.id)
        except FamilyApiError:
            await message.answer("Core недоступен. Попробуй позже.")
            return
        if not items:
            await message.answer(
                "У тебя пока нет семейных подписок.", reply_markup=menu()
            )
            return
        for item in items:
            line = (
                f"#{item['subscription_id']} · {escape(item['label'])} "
                f"({escape(item['status'])})"
            )
            if item.get("subscription_url"):
                line += f"\n<code>{escape(item['subscription_url'])}</code>"
            markup = None
            if item["status"] == "active" and item.get("subscription_url"):
                markup = subscription_buttons(
                    item["subscription_id"], item["subscription_url"]
                )
            await message.answer(line, reply_markup=markup)

    @router.message(Command("revoke"))
    async def revoke_command(message: Message, command: CommandObject) -> None:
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
            reply_markup=confirm_buttons(subscription_id),
        )

    @router.message(CreateFlow.label)
    async def create_from_label(message: Message, state: FSMContext) -> None:
        if not authorized(message):
            return
        label = (message.text or "").strip()
        if not label or label.startswith("/"):
            await message.answer("Введи текстовую метку или нажми «Отмена».")
            return
        if len(label) > 80:
            await message.answer("Метка слишком длинная: максимум 80 символов.")
            return
        if await create_item(message, label):
            await state.clear()

    @router.callback_query(F.data.startswith("family:revoke:"))
    async def revoke_prompt(call: CallbackQuery) -> None:
        if not authorized_callback(call):
            await call.answer("Нет доступа", show_alert=True)
            return
        try:
            subscription_id = int((call.data or "").rsplit(":", 1)[1])
            if subscription_id <= 0:
                raise ValueError
        except ValueError:
            await call.answer("Некорректный ID", show_alert=True)
            return
        await call.message.edit_reply_markup(reply_markup=None)
        await call.message.answer(
            f"Отозвать подписку #{subscription_id}? Это отключит VPN-доступ.",
            reply_markup=confirm_buttons(subscription_id),
        )
        await call.answer()

    @router.callback_query(F.data.startswith("family:cancel:"))
    async def revoke_cancel(call: CallbackQuery) -> None:
        if not authorized_callback(call):
            await call.answer("Нет доступа", show_alert=True)
            return
        await call.message.edit_text("Отзыв отменён.")
        await call.answer()

    @router.callback_query(F.data.startswith("family:confirm:"))
    async def revoke_confirm(call: CallbackQuery) -> None:
        if not authorized_callback(call):
            await call.answer("Нет доступа", show_alert=True)
            return
        try:
            subscription_id = int((call.data or "").rsplit(":", 1)[1])
            if subscription_id <= 0:
                raise ValueError
            item = await core.revoke(
                subscription_id, actor_telegram_id=call.from_user.id
            )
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

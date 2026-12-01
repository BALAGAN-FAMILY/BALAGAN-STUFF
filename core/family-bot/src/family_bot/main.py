from __future__ import annotations

import asyncio
import logging
from contextlib import suppress
from html import escape

from aiogram import Bot, Dispatcher, F, Router
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.filters import Command, CommandObject
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.fsm.storage.memory import SimpleEventIsolation
from aiogram.types import (
    CallbackQuery,
    CopyTextButton,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    KeyboardButton,
    Message,
    ReplyKeyboardMarkup,
)

from .chat_ui import ChatUI, CleanChatMiddleware
from .config import Settings, get_settings
from .core_client import FamilyApiError, FamilyCoreClient
from .rotation import ROTATE_BUTTON, RotationUX

CREATE_BUTTON = "➕ Создать подписку"
LIST_BUTTON = "📋 Мои подписки"
CANCEL_BUTTON = "Отмена"
PAGE_SIZE = 10
STATUS_LABELS = {"active": "Активна", "deleting": "Отзывается", "deleted": "Отозвана"}


class CreateFlow(StatesGroup):
    label = State()


def menu() -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(
        keyboard=[
            [KeyboardButton(text=CREATE_BUTTON)],
            [KeyboardButton(text=LIST_BUTTON)],
            [KeyboardButton(text=ROTATE_BUTTON)],
        ],
        resize_keyboard=True,
    )


def back_button() -> InlineKeyboardButton:
    return InlineKeyboardButton(text="← К подпискам", callback_data="family:list:0")


def subscription_buttons(
    subscription_id: int, subscription_url: str | None, *, allow_revoke: bool = True
) -> InlineKeyboardMarkup:
    rows = []
    if subscription_url:
        rows.append(
            [
                InlineKeyboardButton(
                    text="📋 Скопировать ссылку",
                    copy_text=CopyTextButton(text=subscription_url),
                )
            ]
        )
    if allow_revoke:
        rows.append(
            [
                InlineKeyboardButton(
                    text="Отозвать", callback_data=f"family:revoke:{subscription_id}"
                )
            ]
        )
    rows.append([back_button()])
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


def list_buttons(items: list[dict], page: int) -> tuple[InlineKeyboardMarkup, int, int]:
    pages = max(1, (len(items) + PAGE_SIZE - 1) // PAGE_SIZE)
    page = max(0, min(page, pages - 1))
    rows = [
        [
            InlineKeyboardButton(
                text=f"{'🟢' if item['status'] == 'active' else '⚪'} {item['label']}",
                callback_data=f"family:show:{item['subscription_id']}",
            )
        ]
        for item in items[page * PAGE_SIZE : (page + 1) * PAGE_SIZE]
    ]
    navigation = []
    if page:
        navigation.append(
            InlineKeyboardButton(
                text="← Назад", callback_data=f"family:list:{page - 1}"
            )
        )
    if page + 1 < pages:
        navigation.append(
            InlineKeyboardButton(
                text="Далее →", callback_data=f"family:list:{page + 1}"
            )
        )
    if navigation:
        rows.append(navigation)
    return InlineKeyboardMarkup(inline_keyboard=rows), page, pages


def build_router(
    settings: Settings,
    core: FamilyCoreClient,
    ui: ChatUI | None = None,
    rotation: RotationUX | None = None,
) -> Router:
    router = Router()
    ui = ui or ChatUI()
    cleaner = CleanChatMiddleware(ui, settings.allowed_admin_ids)
    router.message.outer_middleware(cleaner)
    router.callback_query.outer_middleware(cleaner)
    (rotation or RotationUX(settings, core, ui, menu)).bind(router)

    async def card(message: Message, item: dict, *, created: bool = False) -> None:
        status = STATUS_LABELS.get(item["status"], item["status"])
        text = f"<b>{escape(item['label'])}</b> · {escape(status)}"
        if created:
            text = "Подписка создана.\n" + text
        url = item.get("subscription_url")
        if url:
            text += f"\n\n<code>{escape(url)}</code>"
        await ui.show(
            message,
            text,
            reply_markup=subscription_buttons(
                item["subscription_id"], url, allow_revoke=item["status"] == "active"
            ),
        )

    async def listing(message: Message, actor_id: int, page: int = 0) -> None:
        try:
            items = await core.list(actor_telegram_id=actor_id)
        except FamilyApiError:
            await ui.show(
                message,
                "Не удалось загрузить подписки. Попробуй позже.",
                reply_markup=menu(),
            )
            return
        if not items:
            await ui.show(
                message, "У тебя пока нет семейных подписок.", reply_markup=menu()
            )
            return
        markup, page, pages = list_buttons(items, page)
        text = f"Твои подписки: {len(items)}. Выбери нужную."
        if pages > 1:
            text += f"\nСтраница {page + 1} из {pages}."
        await ui.show(message, text, reply_markup=markup)

    async def create_item(message: Message, label: str) -> bool:
        try:
            item = await core.create(label, actor_telegram_id=message.from_user.id)
        except FamilyApiError as exc:
            await ui.show(
                message,
                "Метка уже занята. Введи другую."
                if exc.status_code == 409
                else "Не удалось создать подписку. Попробуй позже.",
                reply_markup=menu(),
            )
            return False
        await card(message, item, created=True)
        return True

    async def confirmation(
        message: Message, actor_id: int, subscription_id: int
    ) -> None:
        item = await core.get(subscription_id, actor_telegram_id=actor_id)
        if item["status"] != "active":
            await card(message, item)
            return
        await ui.show(
            message,
            f"Отозвать подписку «{escape(item['label'])}»? Это отключит VPN-доступ.",
            reply_markup=confirm_buttons(subscription_id),
        )

    @router.message(Command("start"))
    async def start(message: Message, state: FSMContext) -> None:
        await state.clear()
        await ui.show(message, "Family VPN: выбери действие.", reply_markup=menu())

    @router.message(Command("cancel"))
    @router.message(F.text == CANCEL_BUTTON)
    async def cancel(message: Message, state: FSMContext) -> None:
        await state.clear()
        await ui.show(message, "Отменено.", reply_markup=menu())

    @router.message(Command("new"))
    @router.message(F.text == CREATE_BUTTON)
    async def create(
        message: Message, state: FSMContext, command: CommandObject | None = None
    ) -> None:
        label = (command.args or "").strip() if command else ""
        if label:
            await state.clear()
            await create_item(message, label)
            return
        await state.set_state(CreateFlow.label)
        await ui.show(
            message,
            "Напиши имя или метку родственника, например mama. Для отмены: /cancel.",
            reply_markup=menu(),
        )

    @router.message(Command("list"))
    @router.message(F.text.in_({LIST_BUTTON, "Подписки", "Мои подписки"}))
    async def list_items(message: Message, state: FSMContext) -> None:
        await state.clear()
        await listing(message, message.from_user.id)

    @router.message(Command("revoke"))
    async def revoke_command(
        message: Message, state: FSMContext, command: CommandObject
    ) -> None:
        await state.clear()
        try:
            subscription_id = int((command.args or "").strip())
            if not 0 < subscription_id <= 2**63 - 1:
                raise ValueError
            await confirmation(message, message.from_user.id, subscription_id)
        except ValueError:
            await ui.show(message, "Укажи ID: /revoke 123", reply_markup=menu())
        except FamilyApiError:
            await ui.show(
                message,
                "Подписка недоступна или не принадлежит тебе.",
                reply_markup=menu(),
            )

    @router.message(CreateFlow.label)
    async def create_from_label(message: Message, state: FSMContext) -> None:
        label = (message.text or "").strip()
        if not label or label.startswith("/"):
            await ui.show(
                message,
                "Введи текстовую метку или нажми «Отмена».",
                reply_markup=menu(),
            )
            return
        if len(label) > 80:
            await ui.show(
                message,
                "Метка слишком длинная: максимум 80 символов.",
                reply_markup=menu(),
            )
            return
        if await create_item(message, label):
            await state.clear()

    @router.callback_query(F.data.startswith("family:"))
    async def subscription_action(call: CallbackQuery, state: FSMContext) -> None:
        try:
            _, action, raw_id = (call.data or "").split(":")
            value = int(raw_id)
            if action not in {"list", "show", "revoke", "confirm", "cancel"}:
                raise ValueError
            if not (0 if action == "list" else 1) <= value <= 2**63 - 1:
                raise ValueError
        except ValueError:
            await call.answer("Некорректная кнопка", show_alert=True)
            return
        await call.answer()
        await state.clear()
        try:
            if action == "list":
                await listing(call.message, call.from_user.id, value)
            elif action == "revoke":
                await confirmation(call.message, call.from_user.id, value)
            else:
                if action == "confirm":
                    item = await core.revoke(value, actor_telegram_id=call.from_user.id)
                else:
                    item = await core.get(value, actor_telegram_id=call.from_user.id)
                await card(call.message, item)
        except FamilyApiError:
            await ui.show(
                call.message,
                "Подписка недоступна или не принадлежит тебе.",
                reply_markup=InlineKeyboardMarkup(inline_keyboard=[[back_button()]]),
            )

    @router.message()
    async def unknown(message: Message) -> None:
        await ui.show(message, "Выбери действие в меню.", reply_markup=menu())

    return router


async def main() -> None:
    logging.basicConfig(level=logging.INFO)
    settings = get_settings()
    core = FamilyCoreClient(
        settings.core_url,
        settings.core_api_key.get_secret_value(),
        rotation_source=settings.rotation_source_name,
    )
    ui = ChatUI(settings.state_path)
    bot = Bot(
        settings.token.get_secret_value(),
        default=DefaultBotProperties(parse_mode=ParseMode.HTML),
    )
    dispatcher = Dispatcher(events_isolation=SimpleEventIsolation())
    rotation = RotationUX(settings, core, ui, menu)
    dispatcher.include_router(build_router(settings, core, ui, rotation))
    notifications = asyncio.create_task(
        rotation.poll(bot), name="rotation-notifications"
    )
    try:
        await dispatcher.start_polling(bot)
    finally:
        notifications.cancel()
        try:
            with suppress(asyncio.CancelledError):
                await notifications
        finally:
            ui.close()
            await core.close()
            await bot.session.close()


def run() -> None:
    asyncio.run(main())

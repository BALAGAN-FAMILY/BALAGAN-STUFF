from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from datetime import UTC, datetime
from html import escape
from typing import Literal
from urllib.parse import urlsplit
from uuid import UUID

from aiogram import Bot, F, Router
from aiogram.exceptions import TelegramAPIError
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.types import (
    CallbackQuery,
    CopyTextButton,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    LinkPreviewOptions,
    Message,
    ReplyKeyboardMarkup,
)
from pydantic import BaseModel, ConfigDict, ValidationError, field_validator

from .chat_ui import ChatUI
from .config import Settings
from .core_client import FamilyApiError, FamilyCoreClient

logger = logging.getLogger(__name__)
ROTATE_BUTTON = "Обновить ноду"
Phase = Literal[
    "confirmation",
    "queued",
    "provisioning",
    "awaiting_test",
    "migrating",
    "waiting_retirement",
    "switched",
    "rolling_back",
    "cancelled",
    "complete",
    "cleanup",
    "rejected",
    "failed",
]


class Rotation(BaseModel):
    model_config = ConfigDict(extra="ignore", hide_input_in_errors=True)

    id: UUID
    stage: Phase
    switched_at: datetime | None = None
    test_subscription_url: str | None = None
    retirement_at: datetime | None = None
    old_retirement_mode: Literal["manual", "managed"] = "manual"
    can_retry: bool = False

    @field_validator("test_subscription_url")
    @classmethod
    def safe_test_url(cls, value: str | None) -> str | None:
        if value is not None:
            url = urlsplit(value)
            if (
                url.scheme not in {"https", "http"}
                or not url.hostname
                or url.username
                or url.password
                or len(value) > 256
                or any(ord(char) < 33 for char in value)
            ):
                raise ValueError("invalid test subscription URL")
        return value

    @property
    def test_ready(self) -> bool:
        return self.stage == "awaiting_test" and bool(self.test_subscription_url)


def operation(payload: dict) -> Rotation:
    try:
        return Rotation.model_validate(payload)
    except ValidationError:
        raise FamilyApiError() from None


def button(text: str, action: str, operation_id: UUID) -> InlineKeyboardButton:
    return InlineKeyboardButton(
        text=text, callback_data=f"rotation:{action}:{operation_id}"
    )


def rotation_card(item: Rotation) -> tuple[str, InlineKeyboardMarkup]:
    texts = {
        "confirmation": (
            "Создать новую VPS для проверки?\n\n"
            "До нажатия «Да, создать VPS» ресурсы не создаются и расходов нет. "
            "После подтверждения провайдер начнёт начислять плату за новую VPS. "
            "Переключение на новую ноду произойдёт после успешного теста. "
            "При копировании диска действующая нода временно останавливается "
            "для первого снимка и снова при окончательном переносе."
        ),
        "queued": "Запуск подтверждён. Обновление ноды в очереди.",
        "provisioning": (
            "Создаём и настраиваем тестовую VPS. "
            "Бот сам пришлёт ссылку, когда она будет готова."
        ),
        "awaiting_test": (
            "Тестовая нода готова. Скопируй ссылку, импортируй подписку в VPN-клиент "
            "и проверь подключение с телефона.\n\n"
            "«Работает» запустит перенос клиентов и переключение после проверок. "
            "«Не работает» удалит тестовую VPS и DNS; действующая нода сохранится."
            if item.test_ready
            else "Ожидаем тестовую ссылку от Core. Бот пришлёт её автоматически."
        ),
        "migrating": (
            "Тест подтверждён. Переносим клиентов, проверяем подписки "
            "и переключаем DNS."
        ),
        "waiting_retirement": (
            "Новая нода работает. Ожидаем завершения очистки тестовых ресурсов."
            if item.old_retirement_mode == "manual"
            else "Новая нода работает. Старая VPS временно сохранена для отката; "
            "операция завершится после её удаления."
        ),
        "complete": "Обновление ноды завершено. Подписки сохранены.",
        "switched": (
            "DNS переключён. Новая нода работает, Core очищает тестовые ресурсы."
        ),
        "rolling_back": (
            "Core выполняет откат после ошибки переключения. Ожидаем результат."
        ),
        "cancelled": "Обновление отменено. Тестовые ресурсы очищены.",
        "cleanup": (
            "Core очищает тестовую VPS, DNS и временные credentials. "
            "Действующая нода сохранена. Повтор станет доступен после очистки."
        ),
        "rejected": (
            "Попытка отменена. Очистка завершена, действующая нода сохранена. "
            "Можно оставить всё как есть или подготовить новую попытку в другой сети."
        ),
        "failed": (
            "Обновление остановлено из-за ошибки. "
            "Новая попытка недоступна до восстановления. "
            "Нажми «Восстановить», чтобы проверить и подтвердить очистку или откат."
        ),
    }
    text = f"<b>Обновление ноды</b>\n\n{texts[item.stage]}"
    rows = []
    if item.stage == "confirmation":
        rows.append([button("Да, создать VPS", "start", item.id)])
    if item.stage == "failed":
        rows.append([button("Восстановить", "recover", item.id)])
    if item.test_ready:
        rows.append(
            [
                InlineKeyboardButton(
                    text="📋 Скопировать тестовую ссылку",
                    copy_text=CopyTextButton(text=item.test_subscription_url),
                )
            ]
        )
        rows.append(
            [
                button("Работает", "approve", item.id),
                button("Не работает", "reject", item.id),
            ]
        )
        text += f"\n\n<code>{escape(item.test_subscription_url)}</code>"
    if item.stage in {"switched", "waiting_retirement"} and (
        item.retirement_at and item.old_retirement_mode == "managed"
    ):
        deadline = (
            item.retirement_at.replace(tzinfo=UTC)
            if (item.retirement_at.tzinfo is None)
            else item.retirement_at.astimezone(UTC)
        )
        text += f"\nУдаление старой VPS не раньше {deadline:%d.%m.%Y %H:%M} UTC."
    if item.old_retirement_mode == "manual" and item.stage in {
        "switched",
        "waiting_retirement",
        "complete",
    }:
        text += "\nСтарую VPS другого провайдера оператор должен удалить вручную."
    if item.stage == "rejected" and item.can_retry:
        rows.append([button("Попробовать снова", "retry", item.id)])
    if item.stage in {"complete", "cancelled"}:
        rows.append([button("Подготовить новое обновление", "prepare", item.id)])
    rows.append([button("Обновить статус", "show", item.id)])
    if item.stage in {
        "confirmation",
        "awaiting_test",
        "rejected",
        "cancelled",
        "complete",
        "failed",
    }:
        rows.append([button("Оставить как есть", "leave", item.id)])
    return text, InlineKeyboardMarkup(inline_keyboard=rows)


def recovery_card(item: Rotation) -> tuple[str, InlineKeyboardMarkup]:
    effect = (
        "DNS уже переключался. Core выполнит откат на прежнюю ноду, "
        "затем очистит тестовую VPS, DNS и временные данные. "
        "Откат может прервать текущие подключения."
        if item.switched_at
        else "DNS ещё не переключался. Core очистит тестовую VPS, DNS и временные "
        "данные неудачной попытки. Действующая нода останется прежней."
    )
    return (
        f"<b>Подтвердить восстановление?</b>\n\n{effect}\n\n"
        "Новая VPS не создаётся. До отдельного подтверждения "
        "восстановление не начнётся.",
        InlineKeyboardMarkup(
            inline_keyboard=[
                [button("Подтвердить восстановление", "recover_confirm", item.id)],
                [button("Назад", "show", item.id)],
                [button("Оставить как есть", "leave", item.id)],
            ]
        ),
    )


class RotationUX:
    def __init__(
        self,
        settings: Settings,
        core: FamilyCoreClient,
        ui: ChatUI,
        menu: Callable[[], ReplyKeyboardMarkup],
    ) -> None:
        self.settings = settings
        self.core = core
        self.ui = ui
        self.menu = menu
        # Admins have separate chat locks but operate on one shared Core operation.
        self.operation_lock = asyncio.Lock()

    async def show(
        self, message: Message, item: Rotation, *, recovery: bool = False
    ) -> None:
        text, markup = recovery_card(item) if recovery else rotation_card(item)
        try:
            await self.ui.show(
                message,
                text,
                reply_markup=markup,
                link_preview_options=LinkPreviewOptions(is_disabled=True),
                request_timeout=10,
            )
        except TelegramAPIError:
            logger.warning("Rotation card deferred for admin %s", message.chat.id)
            return
        self.ui.mark_rotation(
            message.chat.id, str(item.id), item.stage, item.test_ready
        )

    async def error(self, message: Message, operation_id: str | None = None) -> None:
        markup = (
            InlineKeyboardMarkup(
                inline_keyboard=[
                    [button("Обновить статус", "show", UUID(operation_id))]
                ]
            )
            if operation_id
            else self.menu()
        )
        await self.ui.show(
            message,
            "Не удалось получить ответ Core. Результат действия мог сохраниться. "
            "Обнови статус перед повтором; бот продолжит проверять операцию.",
            reply_markup=markup,
        )

    def bind(self, router: Router) -> None:
        @router.message(Command("rotate"))
        @router.message(F.text == ROTATE_BUTTON)
        async def open_rotation(message: Message, state: FSMContext) -> None:
            await state.clear()
            async with self.operation_lock:
                try:
                    payload = await self.core.current_rotation(
                        actor_telegram_id=message.from_user.id
                    )
                    if payload is None:
                        payload = await self.core.prepare_rotation(
                            actor_telegram_id=message.from_user.id
                        )
                    await self.show(message, operation(payload))
                except FamilyApiError:
                    await self.error(message)

        @router.callback_query(F.data.startswith("rotation:"))
        async def rotation_action(call: CallbackQuery, state: FSMContext) -> None:
            try:
                _, action, raw_id = (call.data or "").split(":")
                if action not in {
                    "show",
                    "start",
                    "approve",
                    "reject",
                    "retry",
                    "leave",
                    "prepare",
                    "recover",
                    "recover_confirm",
                }:
                    raise ValueError
                operation_id = str(UUID(raw_id))
            except ValueError:
                await call.answer("Некорректная кнопка", show_alert=True)
                return
            try:
                await call.answer()
            except TelegramAPIError:
                return
            recovery = (await state.get_data()).get("rotation_recovery")
            await state.clear()
            async with self.operation_lock:
                try:
                    item = operation(
                        await self.core.get_rotation(
                            operation_id, actor_telegram_id=call.from_user.id
                        )
                    )
                    if str(item.id) != operation_id:
                        raise FamilyApiError()
                    expected = {
                        "start": {"confirmation"},
                        "approve": {"awaiting_test"},
                        "reject": {"awaiting_test"},
                        "retry": {"rejected"},
                        "prepare": {"complete", "cancelled"},
                        "recover": {"failed"},
                        "recover_confirm": {"failed"},
                    }
                    if action in expected and item.stage not in expected[action]:
                        await self.show(call.message, item)
                        return
                    if (action == "approve" and not item.test_ready) or (
                        action == "retry" and not item.can_retry
                    ):
                        await self.show(call.message, item)
                        return
                    if action in {"recover", "recover_confirm"}:
                        expected_recovery = {
                            "id": operation_id,
                            "switched_at": item.switched_at.isoformat()
                            if item.switched_at
                            else None,
                        }
                        if action == "recover" or recovery != expected_recovery:
                            await self.show(call.message, item, recovery=True)
                            await state.update_data(rotation_recovery=expected_recovery)
                            return
                        item = operation(
                            await self.core.recover_rotation(
                                operation_id, actor_telegram_id=call.from_user.id
                            )
                        )
                    elif action == "leave":
                        if item.stage in {"confirmation", "awaiting_test"}:
                            item = operation(
                                await self.core.cancel_rotation(
                                    operation_id, actor_telegram_id=call.from_user.id
                                )
                            )
                        else:
                            await self.ui.show(
                                call.message,
                                "Новая попытка не запущена. "
                                "Текущее состояние сохранено.",
                                reply_markup=self.menu(),
                            )
                            return
                    elif action == "prepare":
                        item = operation(
                            await self.core.prepare_rotation(
                                actor_telegram_id=call.from_user.id
                            )
                        )
                    elif action != "show":
                        methods = {
                            "start": self.core.start_rotation,
                            "approve": self.core.approve_rotation,
                            "reject": self.core.reject_rotation,
                            "retry": self.core.retry_rotation,
                        }
                        item = operation(
                            await methods[action](
                                operation_id, actor_telegram_id=call.from_user.id
                            )
                        )
                    await self.show(call.message, item)
                except FamilyApiError as exc:
                    if exc.status_code == 409:
                        # Another admin or worker may have advanced the stage.
                        try:
                            item = operation(
                                await self.core.get_rotation(
                                    operation_id, actor_telegram_id=call.from_user.id
                                )
                            )
                            await self.show(call.message, item)
                            return
                        except FamilyApiError:
                            pass
                    await self.error(call.message, operation_id)

    async def poll_once(self, bot: Bot) -> None:
        for actor_id in sorted(self.settings.allowed_admin_ids):
            try:
                async with self.ui.lock(actor_id):
                    async with self.operation_lock:
                        payload = await self.core.current_rotation(
                            actor_telegram_id=actor_id
                        )
                        if payload is None:
                            continue
                        item = operation(payload)
                        if item.stage == "confirmation" or self.ui.rotation_notified(
                            actor_id, str(item.id), item.stage, item.test_ready
                        ):
                            continue
                        text, markup = rotation_card(item)
                        await self.ui.notify(
                            bot,
                            actor_id,
                            text,
                            reply_markup=markup,
                            link_preview_options=LinkPreviewOptions(is_disabled=True),
                            request_timeout=10,
                        )
                        self.ui.mark_rotation(
                            actor_id, str(item.id), item.stage, item.test_ready
                        )
            except (FamilyApiError, TelegramAPIError):
                # HTTP/Telegram exception bodies can contain credentials and test URLs.
                logger.warning("Rotation notification deferred for admin %s", actor_id)

    async def poll(self, bot: Bot) -> None:
        while True:
            await self.poll_once(bot)
            await asyncio.sleep(self.settings.rotation_poll_interval)

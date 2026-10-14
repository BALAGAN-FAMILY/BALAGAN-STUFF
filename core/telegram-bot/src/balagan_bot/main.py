from __future__ import annotations

import asyncio
import json
import logging
from datetime import UTC, datetime
from html import escape
from zoneinfo import ZoneInfo

from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.exceptions import TelegramAPIError
from aiogram.types import BotCommand, MenuButtonCommands

from .billing_client import BillingClient, BillingError
from .config import Settings, get_settings
from .dashboard import Dashboard
from .handlers import router
from .keyboards import subscription_button
from .texts import PRE_START_DESCRIPTION, expiry_reminder, subscription_ready

PUBLIC_COMMANDS = (
    BotCommand(command="start", description="Запустить бота"),
    BotCommand(command="menu", description="Главное меню"),
    BotCommand(command="subscriptions", description="Мои подписки"),
    BotCommand(command="plans", description="Выбрать тариф"),
    BotCommand(command="promo", description="Применить промокод"),
    BotCommand(command="help", description="Инструкция"),
    BotCommand(command="support", description="Поддержка"),
)


async def notification_worker(
    bot: Bot,
    billing: BillingClient,
    dashboard: Dashboard,
    settings: Settings,
    stop: asyncio.Event,
    interval: float,
) -> None:
    while not stop.is_set():
        try:
            items = await billing.notifications()
        except (
            BillingError,
            OSError,
            json.JSONDecodeError,
        ):
            logging.getLogger(__name__).exception("notification poll retry")
            items = []
        for item in items:
            try:
                await deliver_notification(bot, billing, dashboard, settings, item)
            except (
                BillingError,
                TelegramAPIError,
                OSError,
                KeyError,
                json.JSONDecodeError,
                ValueError,
            ):
                logging.getLogger(__name__).exception(
                    "notification delivery retry",
                    extra={"notification_id": item.get("notification_id")},
                )
        try:
            await asyncio.wait_for(stop.wait(), timeout=interval)
        except TimeoutError:
            pass


async def deliver_notification(
    bot: Bot,
    billing: BillingClient,
    dashboard: Dashboard,
    settings: Settings,
    item: dict,
) -> None:
    payload = item["payload"]
    if item["kind"] == "entitlement.active":
        url = payload["subscription_url"]
        telegram_id = item["telegram_id"]
        await dashboard.show(
            bot,
            telegram_id,
            telegram_id,
            subscription_ready(payload.get("expires_at")),
            subscription_button(url),
        )
    elif item["kind"].startswith("subscription.expiring."):
        await bot.send_message(
            item["telegram_id"],
            expiry_reminder(int(payload["hours_left"])),
        )
    elif item["kind"] == "device.overage":
        username = payload.get("username")
        identity = (
            f"@{escape(str(username).lstrip('@'))}"
            if username
            else str(payload.get("telegram_id") or "неизвестен")
        )
        await bot.send_message(
            item["telegram_id"],
            "⚠️ <b>Превышен лимит устройств</b>\n\n"
            f"Пользователь: {identity}\n"
            f"Telegram ID: <code>{payload.get('telegram_id') or '—'}</code>\n"
            f"Core подписка: <code>{payload['subscription_id']}</code>\n"
            f"Устройств: <b>{payload['device_count']}/{payload['device_limit']}</b>\n\n"
            "Подписка продолжает работать. Проверьте раздел «Нарушители».",
        )
    elif item["kind"] == "subscription.reissued":
        url = payload["subscription_url"]
        retire_at = datetime.fromisoformat(payload["retire_at"].replace("Z", "+00:00"))
        retire_moscow = retire_at.astimezone(ZoneInfo("Europe/Moscow"))
        old_link_status = (
            "Старая ссылка и старые конфиги уже не работают."
            if retire_at <= datetime.now(UTC)
            else "Старая ссылка и старые конфиги перестанут работать "
            f"в {retire_moscow.strftime('%H:%M %d.%m.%Y')} МСК."
        )
        await bot.send_message(
            item["telegram_id"],
            "♻️ <b>Ваша подписка перевыпущена</b>\n\n"
            f"Подписка #{payload['old_subscription_id']} заменена на "
            f"#{payload['new_subscription_id']}.\n"
            "Скопируйте новую ссылку и замените старую в VPN-приложении. "
            f"{old_link_status}\n\n"
            f"<code>{escape(url)}</code>",
            reply_markup=subscription_button(url),
        )
    else:
        raise ValueError(f"unsupported notification kind: {item['kind']}")
    await billing.acknowledge(item["notification_id"])


async def sync_profile(bot: Bot) -> None:
    await bot.set_my_description(PRE_START_DESCRIPTION)
    await bot.set_my_commands(PUBLIC_COMMANDS)
    await bot.set_chat_menu_button(menu_button=MenuButtonCommands())


async def main() -> None:
    settings = get_settings()
    logging.basicConfig(level=logging.INFO)
    billing = BillingClient(
        settings.billing_url, settings.billing_service_key.get_secret_value()
    )
    bot = Bot(
        settings.token.get_secret_value(),
        default=DefaultBotProperties(parse_mode=ParseMode.HTML),
    )
    dashboard = Dashboard(settings.ui_state_path)
    dispatcher = Dispatcher()
    dispatcher["billing"] = billing
    dispatcher["settings"] = settings
    dispatcher["dashboard"] = dashboard
    dispatcher.include_router(router)
    stop = asyncio.Event()
    notifications = asyncio.create_task(
        notification_worker(
            bot,
            billing,
            dashboard,
            settings,
            stop,
            settings.notification_poll_seconds,
        )
    )
    try:
        await sync_profile(bot)
        await dispatcher.start_polling(bot)
    finally:
        stop.set()
        await notifications
        await billing.close()
        await bot.session.close()


def run() -> None:
    asyncio.run(main())

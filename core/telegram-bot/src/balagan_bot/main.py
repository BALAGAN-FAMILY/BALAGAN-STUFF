from __future__ import annotations

import asyncio
import json
import logging

from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.exceptions import TelegramAPIError, TelegramBadRequest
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
            except TelegramBadRequest as exc:
                if _chat_not_found(exc):
                    try:
                        await billing.acknowledge(item["notification_id"])
                    except (BillingError, OSError, json.JSONDecodeError):
                        logging.getLogger(__name__).exception(
                            "notification discard retry",
                            extra={"notification_id": item.get("notification_id")},
                        )
                    else:
                        logging.getLogger(__name__).info(
                            "notification discarded: Telegram chat not found",
                            extra={"notification_id": item.get("notification_id")},
                        )
                    continue
                logging.getLogger(__name__).exception(
                    "notification delivery retry",
                    extra={"notification_id": item.get("notification_id")},
                )
            except (
                BillingError,
                TelegramAPIError,
                OSError,
                KeyError,
                json.JSONDecodeError,
            ):
                logging.getLogger(__name__).exception(
                    "notification delivery retry",
                    extra={"notification_id": item.get("notification_id")},
                )
        try:
            await asyncio.wait_for(stop.wait(), timeout=interval)
        except TimeoutError:
            pass


def _chat_not_found(exc: TelegramBadRequest) -> bool:
    return "chat not found" in str(exc).lower()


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

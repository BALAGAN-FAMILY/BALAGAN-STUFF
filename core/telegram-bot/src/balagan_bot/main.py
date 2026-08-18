from __future__ import annotations

import asyncio
import json
import logging

from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.exceptions import TelegramAPIError

from .billing_client import BillingClient, BillingError
from .config import Settings, get_settings
from .dashboard import Dashboard
from .handlers import router
from .keyboards import main_menu, subscription_button
from .texts import PRE_START_DESCRIPTION, WELCOME, subscription_ready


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
            welcome_text=WELCOME,
            welcome_markup=main_menu(is_admin=telegram_id in settings.admin_ids),
        )
    await billing.acknowledge(item["notification_id"])


async def sync_profile(bot: Bot) -> None:
    await bot.set_my_description(PRE_START_DESCRIPTION)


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

"""Точка входа Telegram-бота BALAGAN VPN."""
import asyncio
import logging
import sys

from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode

from app.backend_client import BackendClient
from app.config import get_settings
from app.handlers import admin, menu, payment, start, subscription
from app.middlewares.register_user import RegisterUserMiddleware
from app.scheduler import create_scheduler


def _configure_logging(level: str) -> None:
    logging.basicConfig(
        level=getattr(logging, level.upper(), logging.INFO),
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        stream=sys.stdout,
    )


async def main() -> None:
    settings = get_settings()
    _configure_logging(settings.log_level)
    logger = logging.getLogger(__name__)
    logger.info("Starting BALAGAN VPN bot (env=%s)", settings.app_env)

    backend = BackendClient(
        base_url=settings.backend_url,
        admin_api_key=settings.admin_api_key,
    )
    bot = Bot(
        token=settings.bot_token,
        default=DefaultBotProperties(parse_mode=ParseMode.HTML),
    )
    dp = Dispatcher()

    # Внедряем backend в каждый хендлер через data
    dp["backend"] = backend

    # Middleware: авторегистрация пользователя
    dp.update.middleware(RegisterUserMiddleware())

    # Роутеры
    dp.include_router(start.router)
    dp.include_router(admin.router)
    dp.include_router(menu.router)
    dp.include_router(payment.router)
    dp.include_router(subscription.router)

    # Планировщик
    scheduler = create_scheduler(bot, backend)
    scheduler.start()

    try:
        await dp.start_polling(bot, allowed_updates=dp.resolve_used_update_types())
    finally:
        scheduler.shutdown()
        await backend.close()
        await bot.session.close()
        logger.info("Bot stopped")


if __name__ == "__main__":
    asyncio.run(main())

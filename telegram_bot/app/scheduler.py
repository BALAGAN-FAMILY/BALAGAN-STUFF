"""
APScheduler: ежедневная проверка истекающих подписок.
Уведомление отправляется за 3 дня, 1 день и в день истечения.
"""
import logging
from datetime import datetime, timedelta, timezone

from aiogram import Bot
from apscheduler.schedulers.asyncio import AsyncIOScheduler

from app.backend_client import BackendClient
from app import texts, keyboards

logger = logging.getLogger(__name__)

_REMIND_DAYS = (3, 1, 0)


async def _check_expiring(bot: Bot, backend: BackendClient) -> None:
    """
    Упрощённая реализация: перебираем пользователей через Backend stats.
    Полноценная реализация требует эндпоинта GET /internal/v1/expiring-subscriptions.
    Пока — заглушка, оставлена как extension point.
    """
    logger.debug("Expiry reminder job started")
    # TODO: Backend должен предоставить эндпоинт для получения подписок, истекающих через N дней.
    # Когда эндпоинт будет добавлен — реализовать полный обход пользователей здесь.


def create_scheduler(bot: Bot, backend: BackendClient) -> AsyncIOScheduler:
    scheduler = AsyncIOScheduler(timezone="UTC")
    scheduler.add_job(
        _check_expiring,
        trigger="cron",
        hour=12,
        minute=0,
        kwargs={"bot": bot, "backend": backend},
        id="expiry_reminder",
        replace_existing=True,
    )
    return scheduler

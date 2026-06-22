import asyncio
import logging

from apps.telegram_bot.clients.core_client import CoreApiClient
from packages.common.config import get_settings
from packages.common.http import InternalServiceUnavailableError
from packages.common.logging import configure_logging


async def run() -> None:
    settings = get_settings()
    configure_logging(settings.log_level)

    logger = logging.getLogger("balagan.telegram_bot")
    logger.info("telegram-bot placeholder started")
    core_client = CoreApiClient(
        base_url=settings.core_api_internal_url,
        timeout_seconds=settings.internal_http_timeout_seconds,
    )

    try:
        core_health = await asyncio.to_thread(core_client.get_health)
        logger.info("telegram-bot startup check succeeded: %s", core_health.model_dump())
    except InternalServiceUnavailableError:
        logger.warning("telegram-bot startup check failed: core-api unavailable")

    while True:
        logger.info("telegram-bot heartbeat")
        await asyncio.sleep(30)


if __name__ == "__main__":
    asyncio.run(run())

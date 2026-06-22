import asyncio
import logging

from packages.common.config import get_settings
from packages.common.logging import configure_logging


async def run() -> None:
    settings = get_settings()
    configure_logging(settings.log_level)

    logger = logging.getLogger("balagan.telegram_bot")
    logger.info("telegram-bot placeholder started")

    while True:
        logger.info("telegram-bot heartbeat")
        await asyncio.sleep(30)


if __name__ == "__main__":
    asyncio.run(run())

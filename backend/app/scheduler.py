import asyncio
import logging

from app.config import get_settings

logger = logging.getLogger(__name__)


async def _expiry_loop() -> None:
    interval = get_settings().expiry_check_interval_seconds
    while True:
        await asyncio.sleep(interval)
        try:
            await _run_expiry_check()
        except Exception:
            logger.exception("expiry check failed")


async def _run_expiry_check() -> None:
    # Реализуется в subscription_service.expire_batch()
    # Placeholder до реализации services.
    logger.debug("expiry check: not yet implemented")


def start(loop: asyncio.AbstractEventLoop | None = None) -> asyncio.Task:
    return asyncio.ensure_future(_expiry_loop())

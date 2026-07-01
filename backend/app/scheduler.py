import asyncio
import logging

from app.config import get_settings
from app.db.session import AsyncSessionLocal
from app.services.subscription_service import SubscriptionService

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
    async with AsyncSessionLocal() as session:
        expired_count = await SubscriptionService(session).expire_batch()
        if expired_count:
            logger.info("expired subscriptions processed", extra={"count": expired_count})
        else:
            logger.debug("expiry check completed: no expired subscriptions")


def start(loop: asyncio.AbstractEventLoop | None = None) -> asyncio.Task:
    return asyncio.ensure_future(_expiry_loop())

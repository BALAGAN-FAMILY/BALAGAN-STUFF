import asyncio
import logging

from apps.provisioner.clients.subscriptions_client import SubscriptionsApiClient
from packages.common.config import get_settings
from packages.common.http import InternalServiceUnavailableError
from packages.common.logging import configure_logging


async def run() -> None:
    settings = get_settings()
    configure_logging(settings.log_level)

    logger = logging.getLogger("balagan.provisioner")
    logger.info("provisioner placeholder started")
    subscriptions_client = SubscriptionsApiClient(
        base_url=settings.subscriptions_api_internal_url,
        timeout_seconds=settings.internal_http_timeout_seconds,
    )

    try:
        subscriptions_health = await asyncio.to_thread(subscriptions_client.get_internal_ping)
        logger.info(
            "provisioner startup check succeeded: %s",
            subscriptions_health.model_dump(),
        )
    except InternalServiceUnavailableError:
        logger.warning("provisioner startup check failed: subscriptions-api unavailable")

    while True:
        logger.info("provisioner heartbeat")
        await asyncio.sleep(30)


if __name__ == "__main__":
    asyncio.run(run())

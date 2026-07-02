"""
Точка входа Provisioner.

Последовательность запуска:
  1. reset_stale_jobs() — сброс in_progress задач, зависших при падении Provisioner
  2. run_reconciler_once() — немедленный полный прогон сверки нод
  3. asyncio.gather(run_worker, run_reconciler_loop) — постоянная работа
"""
import asyncio
import logging
import sys

from app.backend_client import BackendClient
from app.config import get_settings
from app.reconciler import run_reconciler_loop, run_reconciler_once
from app.worker import run_worker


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
    logger.info("Provisioner starting (env=%s)", settings.app_env)

    backend = BackendClient(settings.backend_url)

    try:
        # 1. Сброс зависших задач (Provisioner мог упасть в середине обработки)
        reset_count = await backend.reset_stale_jobs()
        if reset_count:
            logger.info("Reset %d stale jobs to pending", reset_count)

        # 2. Немедленный прогон reconciler — поймает расхождения после downtime
        await run_reconciler_once(backend, settings.panel_username, settings.panel_password)

        # 3. Параллельный запуск worker + reconciler loop
        await asyncio.gather(
            run_worker(backend, settings.panel_username, settings.panel_password, settings.poll_interval_seconds),
            run_reconciler_loop(backend, settings.panel_username, settings.panel_password, settings.reconcile_interval_seconds),
        )
    finally:
        await backend.close()


if __name__ == "__main__":
    asyncio.run(main())

import asyncio
import logging
from contextlib import asynccontextmanager
from typing import AsyncGenerator

from fastapi import FastAPI

from app.api.errors import register_exception_handlers
from app.api.internal.router import router as internal_router
from app.api.schemas import HealthResponse
from app.api.v1.router import router as v1_router
from app.api.webhooks.robokassa import router as robokassa_webhook_router
from app.logging_config import setup_logging

logger = logging.getLogger(__name__)

_scheduler_task: asyncio.Task | None = None


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncGenerator[None, None]:
    global _scheduler_task
    setup_logging()
    logger.info("backend starting")

    from app import scheduler
    _scheduler_task = scheduler.start()

    yield

    if _scheduler_task and not _scheduler_task.done():
        _scheduler_task.cancel()
        try:
            await _scheduler_task
        except asyncio.CancelledError:
            pass

    from app.db.session import engine
    await engine.dispose()
    logger.info("backend stopped")


def create_app() -> FastAPI:
    app = FastAPI(
        title="BALAGAN Backend",
        version="0.1.0",
        docs_url="/docs",
        redoc_url=None,
        lifespan=lifespan,
    )

    app.include_router(v1_router)
    app.include_router(internal_router)
    app.include_router(robokassa_webhook_router, tags=["webhooks"])
    register_exception_handlers(app)

    @app.get("/health", response_model=HealthResponse, tags=["health"])
    async def health() -> HealthResponse:
        return HealthResponse(status="ok")

    @app.get("/healthz", include_in_schema=False)
    async def healthz() -> dict[str, str]:
        return {"status": "ok"}

    return app


app = create_app()

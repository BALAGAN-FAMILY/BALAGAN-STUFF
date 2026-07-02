import logging
import sys
from contextlib import asynccontextmanager
from typing import AsyncGenerator

from fastapi import FastAPI

from app.backend_client import BackendClient
from app.config import get_settings
from app.router import router


def _configure_logging(level: str) -> None:
    logging.basicConfig(
        level=getattr(logging, level.upper(), logging.INFO),
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        stream=sys.stdout,
    )


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncGenerator[None, None]:
    settings = get_settings()
    _configure_logging(settings.log_level)
    logger = logging.getLogger(__name__)
    logger.info("Subscription Hub starting (env=%s)", settings.app_env)

    app.state.backend = BackendClient(settings.backend_internal_url)
    yield
    await app.state.backend.close()
    logger.info("Subscription Hub stopped")


def create_app() -> FastAPI:
    app = FastAPI(
        title="BALAGAN Subscription Hub",
        version="0.1.0",
        description="Subscription link delivery service for BALAGAN VPN.",
        docs_url="/docs",
        redoc_url=None,
        lifespan=lifespan,
    )
    app.include_router(router)
    return app


app = create_app()

if __name__ == "__main__":
    import uvicorn
    settings = get_settings()
    uvicorn.run("app.main:app", host=settings.host, port=settings.port, reload=False)

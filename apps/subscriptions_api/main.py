from fastapi import FastAPI

from apps.subscriptions_api.api.health import router as health_router
from apps.subscriptions_api.api.internal_routes import router as internal_router
from packages.common.config import Settings, get_settings
from packages.common.logging import configure_logging


def create_app(settings: Settings | None = None) -> FastAPI:
    app_settings = settings or get_settings()
    configure_logging(app_settings.log_level)

    app = FastAPI(title="BALAGAN Subscriptions API")
    app.state.settings = app_settings
    app.include_router(health_router)
    app.include_router(internal_router)
    return app


app = create_app()

from fastapi import FastAPI

from apps.core_api.api.health import router as health_router
from apps.core_api.api.internal_routes import router as internal_router
from apps.core_api.clients.subscriptions_client import SubscriptionsApiClient
from apps.core_api.services.internal_health_service import InternalHealthService
from packages.common.config import Settings, get_settings
from packages.common.logging import configure_logging


def create_app(settings: Settings | None = None) -> FastAPI:
    app_settings = settings or get_settings()
    configure_logging(app_settings.log_level)
    subscriptions_client = SubscriptionsApiClient(
        base_url=app_settings.subscriptions_api_internal_url,
        timeout_seconds=app_settings.internal_http_timeout_seconds,
    )
    internal_health_service = InternalHealthService(subscriptions_client)

    app = FastAPI(title="BALAGAN Core API")
    app.state.settings = app_settings
    app.state.internal_health_service = internal_health_service
    app.include_router(health_router)
    app.include_router(internal_router)
    return app


app = create_app()

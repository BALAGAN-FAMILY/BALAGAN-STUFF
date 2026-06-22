import httpx

from apps.core_api.clients.subscriptions_client import SubscriptionsApiClient
from apps.core_api.main import create_app
from apps.core_api.services.internal_health_service import InternalHealthService
from packages.common.config import Settings
from packages.common.http import build_http_client
from tests.conftest import create_core_client


def test_core_internal_route_returns_upstream_status() -> None:
    settings = Settings(
        SUBSCRIPTIONS_API_INTERNAL_URL="http://subscriptions-api:8001",
        INTERNAL_HTTP_TIMEOUT_SECONDS=5,
    )

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/internal/ping"
        return httpx.Response(
            status_code=200,
            json={"status": "ok", "service": "subscriptions-api"},
        )

    app = create_app(settings)
    app.state.internal_health_service = InternalHealthService(
        SubscriptionsApiClient(
            base_url=settings.subscriptions_api_internal_url,
            timeout_seconds=settings.internal_http_timeout_seconds,
            client_factory=lambda: build_http_client(
                base_url=settings.subscriptions_api_internal_url,
                timeout_seconds=settings.internal_http_timeout_seconds,
                transport=httpx.MockTransport(handler),
            ),
        )
    )
    client = create_core_client(app)

    response = client.get("/internal/check-subscriptions")

    assert response.status_code == 200
    assert response.json() == {
        "status": "ok",
        "service": "core-api",
        "subscriptions_api": {
            "status": "ok",
            "service": "subscriptions-api",
        },
        "error": None,
    }


def test_core_internal_route_returns_safe_error_when_upstream_unavailable() -> None:
    settings = Settings(
        SUBSCRIPTIONS_API_INTERNAL_URL="http://subscriptions-api:8001",
        INTERNAL_HTTP_TIMEOUT_SECONDS=5,
    )

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(status_code=503, json={"detail": "down"})

    app = create_app(settings)
    app.state.internal_health_service = InternalHealthService(
        SubscriptionsApiClient(
            base_url=settings.subscriptions_api_internal_url,
            timeout_seconds=settings.internal_http_timeout_seconds,
            client_factory=lambda: build_http_client(
                base_url=settings.subscriptions_api_internal_url,
                timeout_seconds=settings.internal_http_timeout_seconds,
                transport=httpx.MockTransport(handler),
            ),
        )
    )
    client = create_core_client(app)

    response = client.get("/internal/check-subscriptions")

    assert response.status_code == 503
    assert response.json() == {
        "status": "error",
        "service": "core-api",
        "subscriptions_api": None,
        "error": "subscriptions-api unavailable",
    }

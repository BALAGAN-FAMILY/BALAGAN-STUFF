import httpx
import pytest

from apps.core_api.clients.subscriptions_client import (
    SubscriptionsApiClient as CoreSubscriptionsApiClient,
)
from apps.provisioner.clients.subscriptions_client import (
    SubscriptionsApiClient as ProvisionerSubscriptionsApiClient,
)
from apps.telegram_bot.clients.core_client import CoreApiClient
from packages.common.http import InternalServiceUnavailableError, build_http_client


def test_core_subscriptions_client_returns_internal_ping() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/internal/ping"
        return httpx.Response(
            status_code=200,
            json={"status": "ok", "service": "subscriptions-api"},
        )

    client = CoreSubscriptionsApiClient(
        base_url="http://subscriptions-api:8001",
        timeout_seconds=5,
        client_factory=lambda: build_http_client(
            base_url="http://subscriptions-api:8001",
            timeout_seconds=5,
            transport=httpx.MockTransport(handler),
        ),
    )

    response = client.get_internal_ping()

    assert response.model_dump() == {"status": "ok", "service": "subscriptions-api"}


def test_core_api_client_returns_health() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/health"
        return httpx.Response(
            status_code=200,
            json={"status": "ok", "service": "core-api"},
        )

    client = CoreApiClient(
        base_url="http://core-api:8000",
        timeout_seconds=5,
        client_factory=lambda: build_http_client(
            base_url="http://core-api:8000",
            timeout_seconds=5,
            transport=httpx.MockTransport(handler),
        ),
    )

    response = client.get_health()

    assert response.model_dump() == {"status": "ok", "service": "core-api"}


def test_provisioner_subscriptions_client_returns_internal_ping() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/internal/ping"
        return httpx.Response(
            status_code=200,
            json={"status": "ok", "service": "subscriptions-api"},
        )

    client = ProvisionerSubscriptionsApiClient(
        base_url="http://subscriptions-api:8001",
        timeout_seconds=5,
        client_factory=lambda: build_http_client(
            base_url="http://subscriptions-api:8001",
            timeout_seconds=5,
            transport=httpx.MockTransport(handler),
        ),
    )

    response = client.get_internal_ping()

    assert response.model_dump() == {"status": "ok", "service": "subscriptions-api"}


def test_internal_client_raises_safe_error_when_service_unavailable() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(status_code=503, json={"detail": "upstream unavailable"})

    client = CoreSubscriptionsApiClient(
        base_url="http://subscriptions-api:8001",
        timeout_seconds=5,
        client_factory=lambda: build_http_client(
            base_url="http://subscriptions-api:8001",
            timeout_seconds=5,
            transport=httpx.MockTransport(handler),
        ),
    )

    with pytest.raises(InternalServiceUnavailableError, match="subscriptions-api unavailable"):
        client.get_internal_ping()

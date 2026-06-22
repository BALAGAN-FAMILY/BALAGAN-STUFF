from apps.core_api.clients.subscriptions_client import SubscriptionsApiClient
from packages.common.http import InternalServiceUnavailableError
from packages.contracts.internal import CoreSubscriptionsCheckResponse


class InternalHealthService:
    def __init__(self, subscriptions_client: SubscriptionsApiClient) -> None:
        self._subscriptions_client = subscriptions_client

    def check_subscriptions_api(self) -> CoreSubscriptionsCheckResponse:
        try:
            subscriptions_status = self._subscriptions_client.get_internal_ping()
        except InternalServiceUnavailableError:
            return CoreSubscriptionsCheckResponse(
                status="error",
                service="core-api",
                error="subscriptions-api unavailable",
            )

        return CoreSubscriptionsCheckResponse(
            status="ok",
            service="core-api",
            subscriptions_api=subscriptions_status,
        )

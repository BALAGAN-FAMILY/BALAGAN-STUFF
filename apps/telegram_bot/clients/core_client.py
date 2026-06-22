from packages.common.http import HttpClientFactory, InternalHttpClient
from packages.contracts.health import HealthResponse


class CoreApiClient:
    def __init__(
        self,
        *,
        base_url: str,
        timeout_seconds: float,
        client_factory: HttpClientFactory | None = None,
    ) -> None:
        self._client = InternalHttpClient(
            service_name="core-api",
            base_url=base_url,
            timeout_seconds=timeout_seconds,
            client_factory=client_factory,
        )

    def get_health(self) -> HealthResponse:
        return self._client.get_model("/health", HealthResponse)

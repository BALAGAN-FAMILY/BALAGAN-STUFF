import logging
from collections.abc import Callable

import httpx
from pydantic import BaseModel

HttpClientFactory = Callable[[], httpx.Client]


class InternalServiceUnavailableError(RuntimeError):
    def __init__(self, service_name: str, message: str | None = None) -> None:
        self.service_name = service_name
        super().__init__(message or f"{service_name} unavailable")


def build_http_client(
    *,
    base_url: str,
    timeout_seconds: float,
    transport: httpx.BaseTransport | None = None,
) -> httpx.Client:
    return httpx.Client(
        base_url=base_url.rstrip("/"),
        timeout=httpx.Timeout(timeout_seconds),
        transport=transport,
    )


class InternalHttpClient:
    def __init__(
        self,
        *,
        service_name: str,
        base_url: str,
        timeout_seconds: float,
        client_factory: HttpClientFactory | None = None,
    ) -> None:
        self._service_name = service_name
        self._base_url = base_url.rstrip("/")
        self._timeout_seconds = timeout_seconds
        self._client_factory = client_factory
        self._logger = logging.getLogger(f"balagan.http.{service_name}")

    def get_model(self, path: str, model_type: type[BaseModel]) -> BaseModel:
        try:
            with self._build_client() as client:
                response = client.get(path)
                response.raise_for_status()
        except httpx.HTTPError as error:
            self._logger.warning(
                "internal http call failed",
                extra={
                    "target_service": self._service_name,
                    "path": path,
                    "base_url": self._base_url,
                },
                exc_info=error,
            )
            raise InternalServiceUnavailableError(self._service_name) from error

        return model_type.model_validate(response.json())

    def _build_client(self) -> httpx.Client:
        if self._client_factory is not None:
            return self._client_factory()
        return build_http_client(
            base_url=self._base_url,
            timeout_seconds=self._timeout_seconds,
        )

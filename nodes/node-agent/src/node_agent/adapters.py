from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx

from .descriptors import InboundDescriptor


class AdapterError(RuntimeError):
    def __init__(
        self,
        code: str,
        message: str,
        *,
        retryable: bool,
        status_code: int | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.retryable = retryable
        self.status_code = status_code

    def as_dict(self) -> dict[str, Any]:
        return {
            "code": self.code,
            "message": str(self),
            "retryable": self.retryable,
            "details": {},
            "causes": [],
        }


@dataclass(frozen=True, slots=True)
class AdapterResult:
    effect: str
    client_config: str | None = None
    info: dict[str, Any] | None = None


class LegacyVpnAgentV0:
    adapter_id = "legacy_vpn_agent_v0"

    def __init__(
        self,
        descriptor: InboundDescriptor,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        if descriptor.adapter != self.adapter_id:
            raise ValueError(f"unsupported adapter: {descriptor.adapter}")
        if descriptor.base_url is None or descriptor.token_file is None:
            raise ValueError("legacy adapter requires base_url and token_file")
        self.descriptor = descriptor
        self._client = client or httpx.AsyncClient(
            base_url=descriptor.base_url, timeout=httpx.Timeout(5)
        )
        self._owns_client = client is None

    async def close(self) -> None:
        if self._owns_client:
            await self._client.aclose()

    async def health(self) -> dict[str, Any]:
        return await self._request("GET", "/health", authenticated=False)

    async def info(self) -> dict[str, Any]:
        return await self._request("GET", "/info")

    async def traffic(self) -> list[dict[str, Any]]:
        body = await self._request("GET", "/traffic")
        samples = body.get("samples")
        if not isinstance(samples, list):
            raise AdapterError(
                "DEPENDENCY_UNAVAILABLE",
                "legacy agent traffic response must contain a samples array",
                retryable=True,
            )
        return [dict(item) for item in samples if isinstance(item, dict)]

    async def execute(self, command_type: str, user_id: str) -> AdapterResult:
        if command_type == "user.upsert":
            body = await self._request("POST", "/users", json={"uuid": user_id})
            return AdapterResult("applied", body.get("config"))
        if command_type == "user.disable":
            await self._request("POST", f"/users/{user_id}/disable")
            return AdapterResult("disabled")
        if command_type == "user.enable":
            await self._request("POST", f"/users/{user_id}/enable")
            return AdapterResult("enabled")
        if command_type == "user.delete":
            await self._request("DELETE", f"/users/{user_id}", absent_is_success=True)
            return AdapterResult("deleted")
        if command_type == "client_configs.get":
            body = await self._request("GET", f"/users/{user_id}/config")
            return AdapterResult("applied", body.get("config"))
        raise AdapterError(
            "UNSUPPORTED_CAPABILITY",
            f"legacy adapter does not support {command_type}",
            retryable=False,
        )

    async def _request(
        self,
        method: str,
        path: str,
        *,
        json: dict[str, Any] | None = None,
        authenticated: bool = True,
        absent_is_success: bool = False,
    ) -> dict[str, Any]:
        headers: dict[str, str] = {}
        if authenticated:
            headers["Authorization"] = f"Bearer {self._read_token()}"
        try:
            response = await self._client.request(
                method, path, headers=headers, json=json
            )
        except httpx.HTTPError as exc:
            raise AdapterError(
                "DEPENDENCY_UNAVAILABLE", str(exc), retryable=True
            ) from exc
        if response.status_code == 404 and absent_is_success:
            return {"success": True, "already_absent": True}
        if response.status_code >= 400:
            retryable = response.status_code == 429 or response.status_code >= 500
            code = "TEMPORARILY_UNAVAILABLE" if retryable else "VALIDATION_FAILED"
            raise AdapterError(
                code,
                f"legacy agent returned HTTP {response.status_code}",
                retryable=retryable,
                status_code=response.status_code,
            )
        try:
            body = response.json()
        except ValueError as exc:
            raise AdapterError(
                "DEPENDENCY_UNAVAILABLE",
                "legacy agent returned invalid JSON",
                retryable=True,
            ) from exc
        if not isinstance(body, dict):
            raise AdapterError(
                "DEPENDENCY_UNAVAILABLE",
                "legacy agent response must be an object",
                retryable=True,
            )
        return body

    def _read_token(self) -> str:
        token_file: Path = self.descriptor.token_file  # type: ignore[assignment]
        try:
            if token_file.stat().st_mode & 0o037:
                raise AdapterError(
                    "DEPENDENCY_UNAVAILABLE",
                    "local adapter token permissions may only allow owner/group read",
                    retryable=False,
                )
            token = token_file.read_text(encoding="utf-8").strip()
        except AdapterError:
            raise
        except OSError as exc:
            raise AdapterError(
                "DEPENDENCY_UNAVAILABLE",
                f"cannot read local adapter token: {exc}",
                retryable=True,
            ) from exc
        if not token:
            raise AdapterError(
                "DEPENDENCY_UNAVAILABLE",
                "local adapter token is empty",
                retryable=True,
            )
        return token

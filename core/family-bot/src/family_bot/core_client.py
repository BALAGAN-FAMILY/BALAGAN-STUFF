from __future__ import annotations

from uuid import UUID

import httpx


class FamilyApiError(RuntimeError):
    def __init__(self, status_code: int | None = None) -> None:
        super().__init__("family API request failed")
        self.status_code = status_code


class FamilyCoreClient:
    def __init__(
        self, base_url: str, api_key: str, *, rotation_source: str = "neth1"
    ) -> None:
        self.rotation_source = rotation_source
        self.http = httpx.AsyncClient(
            base_url=base_url,
            headers={"X-Family-Key": api_key},
            timeout=10,
        )

    async def close(self) -> None:
        await self.http.aclose()

    async def create(self, label: str, *, actor_telegram_id: int) -> dict:
        return await self._request(
            "POST",
            "/api/v1/family/subscriptions",
            actor_telegram_id=actor_telegram_id,
            json={"label": label},
        )

    async def list(self, *, actor_telegram_id: int) -> list[dict]:
        return await self._request(
            "GET", "/api/v1/family/subscriptions", actor_telegram_id=actor_telegram_id
        )

    async def get(self, subscription_id: int, *, actor_telegram_id: int) -> dict:
        return await self._request(
            "GET",
            f"/api/v1/family/subscriptions/{subscription_id}",
            actor_telegram_id=actor_telegram_id,
        )

    async def revoke(self, subscription_id: int, *, actor_telegram_id: int) -> dict:
        return await self._request(
            "POST",
            f"/api/v1/family/subscriptions/{subscription_id}/revoke",
            actor_telegram_id=actor_telegram_id,
        )

    async def current_rotation(self, *, actor_telegram_id: int) -> dict | None:
        return await self._request(
            "GET",
            "/api/v1/family/node-rotations",
            actor_telegram_id=actor_telegram_id,
            params={"source_name": self.rotation_source},
        )

    async def prepare_rotation(self, *, actor_telegram_id: int) -> dict:
        return await self._request(
            "POST",
            "/api/v1/family/node-rotations/prepare",
            actor_telegram_id=actor_telegram_id,
            json={"source_name": self.rotation_source},
        )

    async def get_rotation(self, operation_id: str, *, actor_telegram_id: int) -> dict:
        return await self._rotation_request("GET", operation_id, actor_telegram_id)

    async def start_rotation(
        self, operation_id: str, *, actor_telegram_id: int
    ) -> dict:
        return await self._rotation_request(
            "POST", operation_id, actor_telegram_id, "start"
        )

    async def approve_rotation(
        self, operation_id: str, *, actor_telegram_id: int
    ) -> dict:
        return await self._rotation_request(
            "POST", operation_id, actor_telegram_id, "approve"
        )

    async def reject_rotation(
        self, operation_id: str, *, actor_telegram_id: int
    ) -> dict:
        return await self._rotation_request(
            "POST", operation_id, actor_telegram_id, "reject"
        )

    async def retry_rotation(
        self, operation_id: str, *, actor_telegram_id: int
    ) -> dict:
        return await self._rotation_request(
            "POST", operation_id, actor_telegram_id, "retry"
        )

    async def cancel_rotation(
        self, operation_id: str, *, actor_telegram_id: int
    ) -> dict:
        return await self._rotation_request(
            "POST", operation_id, actor_telegram_id, "cancel"
        )

    async def _rotation_request(
        self, method: str, operation_id: str, actor_id: int, action: str = ""
    ) -> dict:
        operation_id = str(UUID(operation_id))
        suffix = f"/{action}" if action else ""
        body = (
            {"json": {"confirmed": True}}
            if action
            in {
                "start",
                "reject",
                "cancel",
                "recover",
            }
            else {}
        )
        return await self._request(
            method,
            f"/api/v1/family/node-rotations/{operation_id}{suffix}",
            actor_telegram_id=actor_id,
            **body,
        )

    async def recover_rotation(
        self, operation_id: str, *, actor_telegram_id: int
    ) -> dict:
        return await self._rotation_request(
            "POST", operation_id, actor_telegram_id, "recover"
        )

    async def _request(
        self, method: str, path: str, *, actor_telegram_id: int, **kwargs
    ) -> dict | list[dict] | None:
        if type(actor_telegram_id) is not int or not 0 < actor_telegram_id <= 2**63 - 1:
            raise ValueError("actor_telegram_id must be a positive Telegram ID")
        try:
            response = await self.http.request(
                method,
                path,
                headers={"X-Family-Admin-Id": str(actor_telegram_id)},
                **kwargs,
            )
        except httpx.HTTPError:
            raise FamilyApiError() from None
        if response.status_code >= 400:
            raise FamilyApiError(response.status_code)
        try:
            return response.json()
        except ValueError:
            raise FamilyApiError() from None

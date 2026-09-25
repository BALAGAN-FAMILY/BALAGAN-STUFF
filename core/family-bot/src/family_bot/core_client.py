from __future__ import annotations

import httpx


class FamilyApiError(RuntimeError):
    def __init__(self, status_code: int | None = None) -> None:
        super().__init__("family API request failed")
        self.status_code = status_code


class FamilyCoreClient:
    def __init__(self, base_url: str, api_key: str) -> None:
        self.http = httpx.AsyncClient(
            base_url=base_url,
            headers={"X-Family-Key": api_key},
            timeout=10,
        )

    async def close(self) -> None:
        await self.http.aclose()

    async def create(self, label: str) -> dict:
        return await self._request(
            "POST", "/api/v1/family/subscriptions", json={"label": label}
        )

    async def list(self) -> list[dict]:
        return await self._request("GET", "/api/v1/family/subscriptions")

    async def revoke(self, subscription_id: int) -> dict:
        return await self._request(
            "POST", f"/api/v1/family/subscriptions/{subscription_id}/revoke"
        )

    async def _request(self, method: str, path: str, **kwargs) -> dict | list[dict]:
        try:
            response = await self.http.request(method, path, **kwargs)
        except httpx.HTTPError as exc:
            raise FamilyApiError() from exc
        if response.status_code >= 400:
            raise FamilyApiError(response.status_code)
        return response.json()

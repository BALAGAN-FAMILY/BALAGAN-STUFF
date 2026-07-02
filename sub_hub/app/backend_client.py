"""HTTP-клиент к Backend Internal API для получения данных подписки."""
from dataclasses import dataclass
from datetime import datetime

import httpx


class BackendUnavailableError(Exception):
    pass


class BackendError(Exception):
    def __init__(self, status_code: int, detail: str = "") -> None:
        self.status_code = status_code
        super().__init__(detail or f"Backend returned {status_code}")


@dataclass
class NodeData:
    display_name: str
    host: str
    xray_port: int
    reality_pbk: str
    reality_sid: str
    reality_sni: str
    reality_fp: str
    flow: str
    xray_uuid: str

    @classmethod
    def from_dict(cls, d: dict) -> "NodeData":
        return cls(
            display_name=d["display_name"],
            host=d["host"],
            xray_port=d["xray_port"],
            reality_pbk=d["reality_pbk"],
            reality_sid=d["reality_sid"],
            reality_sni=d["reality_sni"],
            reality_fp=d["reality_fp"],
            flow=d["flow"],
            xray_uuid=d["xray_uuid"],
        )


@dataclass
class BundleData:
    user_id: str
    expires_at: datetime | None
    nodes: list[NodeData]

    @classmethod
    def from_dict(cls, d: dict) -> "BundleData":
        expires_raw = d.get("expires_at")
        return cls(
            user_id=d["user_id"],
            expires_at=datetime.fromisoformat(expires_raw) if expires_raw else None,
            nodes=[NodeData.from_dict(n) for n in d.get("nodes", [])],
        )


class BackendClient:
    def __init__(self, base_url: str) -> None:
        self._http = httpx.AsyncClient(base_url=base_url, timeout=10.0)

    async def get_bundle(self, token: str) -> BundleData:
        """
        Получить данные подписки по токену.

        Raises:
            BackendError(404) — токен не найден или нет активной подписки.
            BackendError(N)   — другой HTTP-ошибка от Backend.
            BackendUnavailableError — Backend недоступен (сеть/таймаут).
        """
        try:
            resp = await self._http.get(f"/internal/v1/subscription-bundle/{token}")
        except httpx.RequestError as exc:
            raise BackendUnavailableError(str(exc)) from exc

        if resp.status_code != 200:
            raise BackendError(resp.status_code)

        return BundleData.from_dict(resp.json())

    async def close(self) -> None:
        await self._http.aclose()

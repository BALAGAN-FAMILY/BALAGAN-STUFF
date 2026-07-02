"""
HTTP-клиент к Backend API.
Единственная точка выхода бота наружу (кроме Telegram).
"""
from dataclasses import dataclass
from datetime import datetime

import httpx


class BackendError(Exception):
    def __init__(self, status_code: int, detail: str = "") -> None:
        self.status_code = status_code
        super().__init__(detail or f"Backend returned {status_code}")


class BackendUnavailableError(Exception):
    pass


class UserNotFoundError(BackendError):
    pass


class SubscriptionNotFoundError(BackendError):
    pass


@dataclass
class User:
    id: str
    telegram_id: int
    username: str | None
    full_name: str | None
    is_banned: bool
    created_at: datetime
    updated_at: datetime

    @classmethod
    def from_dict(cls, d: dict) -> "User":
        return cls(
            id=d["id"],
            telegram_id=d["telegram_id"],
            username=d.get("username"),
            full_name=d.get("full_name"),
            is_banned=d.get("is_banned", False),
            created_at=datetime.fromisoformat(d["created_at"]),
            updated_at=datetime.fromisoformat(d["updated_at"]),
        )


@dataclass
class Plan:
    id: str
    code: str
    display_name: str
    duration_days: int
    price_kopecks: int
    sort_order: int

    @classmethod
    def from_dict(cls, d: dict) -> "Plan":
        return cls(
            id=d["id"],
            code=d["code"],
            display_name=d["display_name"],
            duration_days=d["duration_days"],
            price_kopecks=d["price_kopecks"],
            sort_order=d["sort_order"],
        )

    @property
    def price_rubles(self) -> int:
        return self.price_kopecks // 100


@dataclass
class Subscription:
    id: str
    user_id: str
    status: str
    started_at: datetime
    expires_at: datetime | None

    @classmethod
    def from_dict(cls, d: dict) -> "Subscription":
        return cls(
            id=d["id"],
            user_id=d["user_id"],
            status=d["status"],
            started_at=datetime.fromisoformat(d["started_at"]),
            expires_at=datetime.fromisoformat(d["expires_at"]) if d.get("expires_at") else None,
        )

    @property
    def is_active(self) -> bool:
        return self.status == "active"

    @property
    def days_left(self) -> int | None:
        if self.expires_at is None:
            return None
        from datetime import timezone
        now = datetime.now(tz=timezone.utc)
        delta = self.expires_at - now
        return max(0, delta.days)


@dataclass
class Stats:
    user_count: int
    active_subscription_count: int


class BackendClient:
    def __init__(self, base_url: str, admin_api_key: str = "") -> None:
        self._http = httpx.AsyncClient(base_url=base_url, timeout=10.0)
        self._admin_key = admin_api_key

    def _admin_headers(self) -> dict[str, str]:
        return {"X-Admin-Key": self._admin_key}

    async def _request(self, method: str, url: str, **kwargs) -> dict:
        try:
            resp = await self._http.request(method, url, **kwargs)
        except httpx.RequestError as exc:
            raise BackendUnavailableError(str(exc)) from exc

        if resp.status_code == 404:
            raise BackendError(404, "not found")
        if resp.status_code not in (200, 201, 204):
            detail = ""
            try:
                detail = resp.json().get("detail") or resp.json().get("error", {}).get("message", "")
            except Exception:
                pass
            raise BackendError(resp.status_code, detail)

        if resp.status_code == 204 or not resp.content:
            return {}
        return resp.json()

    # ------------------------------------------------------------------
    # Users
    # ------------------------------------------------------------------

    async def upsert_user(
        self,
        telegram_id: int,
        username: str | None,
        full_name: str | None,
    ) -> User:
        data = await self._request(
            "POST",
            "/api/v1/users",
            json={"telegram_id": telegram_id, "username": username, "full_name": full_name},
        )
        return User.from_dict(data)

    async def get_user(self, telegram_id: int) -> User:
        data = await self._request("GET", f"/api/v1/users/{telegram_id}")
        return User.from_dict(data)

    # ------------------------------------------------------------------
    # Plans
    # ------------------------------------------------------------------

    async def list_plans(self) -> list[Plan]:
        data = await self._request("GET", "/api/v1/plans")
        return [Plan.from_dict(p) for p in data]

    # ------------------------------------------------------------------
    # Subscriptions
    # ------------------------------------------------------------------

    async def get_subscription(self, telegram_id: int) -> Subscription | None:
        try:
            data = await self._request("GET", f"/api/v1/users/{telegram_id}/subscription")
            return Subscription.from_dict(data)
        except BackendError as exc:
            if exc.status_code == 404:
                return None
            raise

    # ------------------------------------------------------------------
    # Payments
    # ------------------------------------------------------------------

    async def initiate_payment(self, telegram_id: int, plan_code: str) -> dict:
        return await self._request(
            "POST",
            "/api/v1/payments/initiate",
            json={"telegram_id": telegram_id, "plan_code": plan_code},
        )

    # ------------------------------------------------------------------
    # Tokens / Subscription link
    # ------------------------------------------------------------------

    async def get_token(self, telegram_id: int) -> str:
        data = await self._request("GET", f"/api/v1/users/{telegram_id}/token")
        return data["token"]

    async def reissue_token(self, telegram_id: int) -> str:
        data = await self._request("POST", f"/api/v1/users/{telegram_id}/token/reissue")
        return data["token"]

    # ------------------------------------------------------------------
    # Admin
    # ------------------------------------------------------------------

    async def admin_get_stats(self) -> Stats:
        data = await self._request("GET", "/api/v1/admin/stats", headers=self._admin_headers())
        return Stats(
            user_count=data["user_count"],
            active_subscription_count=data["active_subscription_count"],
        )

    async def admin_grant_subscription(self, telegram_id: int, days: int) -> Subscription:
        data = await self._request(
            "POST",
            "/api/v1/admin/subscriptions/grant",
            json={"telegram_id": telegram_id, "days": days},
            headers=self._admin_headers(),
        )
        return Subscription.from_dict(data)

    async def admin_ban_user(self, telegram_id: int) -> None:
        await self._request(
            "POST",
            "/api/v1/admin/users/ban",
            json={"telegram_id": telegram_id},
            headers=self._admin_headers(),
        )

    async def admin_unban_user(self, telegram_id: int) -> None:
        await self._request(
            "POST",
            "/api/v1/admin/users/unban",
            json={"telegram_id": telegram_id},
            headers=self._admin_headers(),
        )

    async def close(self) -> None:
        await self._http.aclose()

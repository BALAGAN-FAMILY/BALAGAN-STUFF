from dataclasses import dataclass
from datetime import datetime

import httpx


@dataclass(frozen=True)
class CoreUser:
    subscription_id: int
    status: str
    expires_at: datetime | None
    subscription_url: str
    access_tier: str = "regions"
    device_limit: int = 3


class CoreClient:
    def __init__(self, base_url: str, admin_key: str) -> None:
        self.http = httpx.Client(
            base_url=base_url,
            headers={"X-Admin-Key": admin_key},
            timeout=10,
        )

    def get_user_by_telegram_id(self, telegram_id: int) -> CoreUser | None:
        response = self.http.get(f"/api/v1/users/by-telegram-id/{telegram_id}")
        if response.status_code == 404:
            return None
        response.raise_for_status()
        return _user(response.json())

    def create_user(
        self,
        *,
        order_id: int,
        telegram_id: int,
        expires_at: datetime,
        access_tier: str,
        device_limit: int,
    ) -> CoreUser:
        response = self.http.post(
            "/api/v1/subscriptions",
            headers={"Idempotency-Key": f"billing:{order_id}"},
            json={
                "expires_at": expires_at.isoformat(),
                "telegram_id": telegram_id,
                "access_tier": access_tier,
                "device_limit": device_limit,
                "labels": {"telegram_id": str(telegram_id), "order_id": str(order_id)},
            },
        )
        response.raise_for_status()
        return _user(response.json())

    def set_entitlement(
        self,
        *,
        subscription_id: int,
        order_id: int,
        expires_at: datetime,
        access_tier: str,
    ) -> CoreUser:
        response = self.http.put(
            f"/api/v1/subscriptions/{subscription_id}/entitlement",
            json={
                "expires_at": expires_at.isoformat(),
                "access_tier": access_tier,
                "labels": {"order_id": str(order_id)},
            },
        )
        response.raise_for_status()
        return _user(response.json())

    def suspend_user(self, *, subscription_id: int) -> CoreUser:
        response = self.http.post(f"/api/v1/subscriptions/{subscription_id}/suspend")
        response.raise_for_status()
        return _user(response.json())

    def is_subscription_ready(self, subscription_id: int) -> bool:
        response = self.http.post(
            f"/api/v1/subscriptions/{subscription_id}/delivery-check"
        )
        response.raise_for_status()
        return response.json().get("ready") is True

    def device_usage(self, subscription_ids: list[int]) -> dict[int, dict]:
        if not subscription_ids:
            return {}
        response = self.http.post(
            "/api/v1/subscriptions/device-usage",
            json={"subscription_ids": subscription_ids},
            timeout=2,
        )
        response.raise_for_status()
        return {int(item["subscription_id"]): item for item in response.json()}

    def reset_subscription_devices(self, subscription_id: int) -> dict:
        response = self.http.post(
            f"/api/v1/subscriptions/{subscription_id}/devices/reset"
        )
        response.raise_for_status()
        return response.json()

    def device_overages(self) -> list[dict]:
        response = self.http.get("/api/v1/subscriptions/device-overages")
        response.raise_for_status()
        return response.json()

    def prepare_paid_reissue(self, subscription_id: int) -> dict:
        response = self.http.post(
            f"/api/v1/subscriptions/{subscription_id}/reissue/prepare"
        )
        response.raise_for_status()
        return response.json()

    def activate_paid_reissue(self, subscription_id: int) -> dict:
        response = self.http.post(
            f"/api/v1/subscriptions/{subscription_id}/reissue/activate"
        )
        response.raise_for_status()
        return response.json()

    def cancel_paid_reissue(self, subscription_id: int) -> dict:
        response = self.http.post(
            f"/api/v1/subscriptions/{subscription_id}/reissue/cancel"
        )
        response.raise_for_status()
        return response.json()

    def create_refresh_job(
        self, *, scope: str, actor_telegram_id: int, admin_telegram_ids: list[int]
    ) -> dict:
        response = self.http.post(
            "/api/v1/maintenance/refresh-jobs",
            json={
                "scope": scope,
                "actor_telegram_id": actor_telegram_id,
                "admin_telegram_ids": admin_telegram_ids,
            },
        )
        response.raise_for_status()
        return response.json()

    def refresh_job_status(self, job_id: int) -> dict:
        response = self.http.get(f"/api/v1/maintenance/refresh-jobs/{job_id}")
        response.raise_for_status()
        return response.json()

    def close(self) -> None:
        self.http.close()


def _user(data: dict) -> CoreUser:
    expiry = data.get("expires_at")
    return CoreUser(
        subscription_id=int(data.get("subscription_id", data["user_id"])),
        status=data["status"],
        expires_at=datetime.fromisoformat(expiry.replace("Z", "+00:00"))
        if expiry
        else None,
        subscription_url=data["subscription_url"],
        access_tier=data.get("access_tier", "regions"),
        device_limit=int(data.get("device_limit", 3)),
    )

from __future__ import annotations

from dataclasses import dataclass

import httpx


class BillingError(RuntimeError):
    def __init__(self, message: str, *, status_code: int | None = None) -> None:
        super().__init__(message)
        self.status_code = status_code


@dataclass(frozen=True)
class Plan:
    code: str
    display_name: str
    duration_days: int
    price_rubles: int
    access_tier: str = "regions"
    device_limit: int = 5
    discounted_price_rubles: int | None = None
    discount_percent: int | None = None


class BillingClient:
    def __init__(self, base_url: str, service_key: str) -> None:
        self.http = httpx.AsyncClient(
            base_url=base_url,
            headers={"X-Service-Key": service_key},
            timeout=10,
        )

    async def register(
        self,
        telegram_id: int,
        username: str | None,
        full_name: str | None,
        ref_code: str | None = None,
    ) -> None:
        await self._request(
            "POST",
            "/api/v1/customers",
            json={
                "telegram_id": telegram_id,
                "username": username,
                "full_name": full_name,
                "ref_code": ref_code,
            },
        )

    async def apply_promo(self, telegram_id: int, promo_code: str) -> dict:
        return await self._request(
            "POST",
            "/api/v1/promos",
            json={"telegram_id": telegram_id, "promo_code": promo_code},
        )

    async def partner(self, telegram_id: int) -> dict | None:
        return await self._request(
            "GET", f"/api/v1/partners/{telegram_id}", allow_not_found=True
        )

    async def admin_partners(self, actor_telegram_id: int) -> list[dict]:
        return await self._admin_request(
            actor_telegram_id, "GET", "/internal/v1/admin/partners"
        )

    async def admin_partner(self, actor_telegram_id: int, ref_code: str) -> dict | None:
        return await self._admin_request(
            actor_telegram_id,
            "GET",
            f"/internal/v1/admin/partners/{ref_code}",
            allow_not_found=True,
        )

    async def admin_create_partner(
        self,
        actor_telegram_id: int,
        telegram_id: int | None,
        name: str,
        ref_code: str,
        promo_code: str | None,
    ) -> dict:
        return await self._admin_request(
            actor_telegram_id,
            "POST",
            "/internal/v1/admin/partners",
            json={
                "telegram_id": telegram_id,
                "name": name,
                "ref_code": ref_code,
                "promo_code": promo_code,
            },
        )

    async def admin_partner_active(
        self, actor_telegram_id: int, ref_code: str, is_active: bool
    ) -> dict:
        return await self._admin_request(
            actor_telegram_id,
            "POST",
            f"/internal/v1/admin/partners/{ref_code}/active",
            json={"is_active": is_active},
        )

    async def admin_delete_partner(self, actor_telegram_id: int, ref_code: str) -> dict:
        return await self._admin_request(
            actor_telegram_id,
            "DELETE",
            f"/internal/v1/admin/partners/{ref_code}",
        )

    async def admin_discount_promos(self, actor_telegram_id: int) -> list[dict]:
        return await self._admin_request(
            actor_telegram_id, "GET", "/internal/v1/admin/discount-promos"
        )

    async def admin_discount_promo(
        self, actor_telegram_id: int, promo_id: int
    ) -> dict | None:
        return await self._admin_request(
            actor_telegram_id,
            "GET",
            f"/internal/v1/admin/discount-promos/{promo_id}",
            allow_not_found=True,
        )

    async def admin_create_discount_promo(
        self,
        actor_telegram_id: int,
        *,
        code: str,
        discount_percent: int,
        duration_hours: int,
        max_redemptions: int,
    ) -> dict:
        return await self._admin_request(
            actor_telegram_id,
            "POST",
            "/internal/v1/admin/discount-promos",
            json={
                "code": code,
                "discount_percent": discount_percent,
                "duration_hours": duration_hours,
                "max_redemptions": max_redemptions,
            },
        )

    async def admin_update_discount_promo(
        self, actor_telegram_id: int, promo_id: int, **values: int | bool
    ) -> dict:
        return await self._admin_request(
            actor_telegram_id,
            "PATCH",
            f"/internal/v1/admin/discount-promos/{promo_id}",
            json=values,
        )

    async def plans(self, telegram_id: int | None = None) -> list[Plan]:
        params = {"telegram_id": telegram_id} if telegram_id is not None else None
        data = await self._request("GET", "/api/v1/plans", params=params)
        return [Plan(**item) for item in data]

    async def create_order(
        self, telegram_id: int, plan_code: str, idempotency_key: str
    ) -> dict:
        return await self._request(
            "POST",
            "/api/v1/orders",
            json={
                "telegram_id": telegram_id,
                "plan_code": plan_code,
                "idempotency_key": idempotency_key,
            },
        )

    async def renewal_plans(self, telegram_id: int, subscription_id: int) -> list[Plan]:
        data = await self._request(
            "GET",
            f"/api/v1/customers/{telegram_id}/subscriptions/"
            f"{subscription_id}/renewal-plans",
        )
        return [Plan(**item) for item in data]

    async def create_renewal_order(
        self,
        telegram_id: int,
        subscription_id: int,
        plan_code: str,
        idempotency_key: str,
    ) -> dict:
        return await self._request(
            "POST",
            "/api/v1/orders/renewal",
            json={
                "telegram_id": telegram_id,
                "subscription_id": subscription_id,
                "plan_code": plan_code,
                "idempotency_key": idempotency_key,
            },
        )

    async def customer(self, telegram_id: int) -> dict | None:
        return await self._request(
            "GET", f"/api/v1/customers/{telegram_id}", allow_not_found=True
        )

    async def subscriptions(self, telegram_id: int) -> list[dict]:
        return await self._request(
            "GET", f"/api/v1/customers/{telegram_id}/subscriptions"
        )

    async def reset_subscription_devices(
        self, telegram_id: int, subscription_id: int
    ) -> dict:
        return await self._request(
            "POST",
            f"/api/v1/customers/{telegram_id}/subscriptions/"
            f"{subscription_id}/devices/reset",
        )

    async def order(self, order_id: int) -> dict:
        return await self._request("GET", f"/api/v1/orders/{order_id}")

    async def notifications(self) -> list[dict]:
        return await self._request("GET", "/internal/v1/notifications")

    async def acknowledge(self, notification_id: int) -> None:
        await self._request(
            "POST",
            "/internal/v1/notifications/ack",
            json={"notification_id": notification_id},
        )

    async def admin_grant(
        self,
        actor_telegram_id: int,
        telegram_id: int,
        plan_code: str,
        idempotency_key: str,
    ) -> dict:
        return await self._admin_request(
            actor_telegram_id,
            "POST",
            "/internal/v1/admin/grants",
            json={
                "actor_telegram_id": actor_telegram_id,
                "telegram_id": telegram_id,
                "plan_code": plan_code,
                "idempotency_key": idempotency_key,
            },
        )

    async def admin_renew(
        self,
        actor_telegram_id: int,
        telegram_id: int,
        subscription_id: int,
        plan_code: str,
        idempotency_key: str,
    ) -> dict:
        return await self._admin_request(
            actor_telegram_id,
            "POST",
            "/internal/v1/admin/renewals",
            json={
                "actor_telegram_id": actor_telegram_id,
                "telegram_id": telegram_id,
                "subscription_id": subscription_id,
                "plan_code": plan_code,
                "idempotency_key": idempotency_key,
            },
        )

    async def admin_stats(self, actor_telegram_id: int) -> dict:
        return await self._admin_request(
            actor_telegram_id, "GET", "/internal/v1/admin/stats"
        )

    async def admin_create_refresh_job(
        self, actor_telegram_id: int, scope: str
    ) -> dict:
        return await self._admin_request(
            actor_telegram_id,
            "POST",
            "/internal/v1/admin/refresh-jobs",
            json={"scope": scope},
        )

    async def admin_refresh_job_status(
        self, actor_telegram_id: int, job_id: int
    ) -> dict:
        return await self._admin_request(
            actor_telegram_id,
            "GET",
            f"/internal/v1/admin/refresh-jobs/{job_id}",
        )

    async def admin_device_overages(self, actor_telegram_id: int) -> list[dict]:
        return await self._admin_request(
            actor_telegram_id, "GET", "/internal/v1/admin/device-overages"
        )

    async def admin_start_reissue(
        self, actor_telegram_id: int, telegram_id: int, subscription_id: int
    ) -> dict:
        return await self._admin_request(
            actor_telegram_id,
            "POST",
            f"/internal/v1/admin/subscriptions/{subscription_id}/reissue",
            json={"telegram_id": telegram_id},
        )

    async def admin_reissue_status(
        self, actor_telegram_id: int, subscription_id: int
    ) -> dict:
        return await self._admin_request(
            actor_telegram_id,
            "GET",
            f"/internal/v1/admin/subscriptions/{subscription_id}/reissue",
        )

    async def admin_customer(self, actor_telegram_id: int, query: str) -> dict | None:
        return await self._admin_request(
            actor_telegram_id,
            "GET",
            "/internal/v1/admin/customers",
            params={"query": query},
            allow_not_found=True,
        )

    async def admin_suspend(self, actor_telegram_id: int, telegram_id: int) -> dict:
        return await self._admin_request(
            actor_telegram_id,
            "POST",
            f"/internal/v1/admin/customers/{telegram_id}/suspend",
            json={"actor_telegram_id": actor_telegram_id},
        )

    async def confirm_test_payment(self, telegram_id: int, order_id: int) -> dict:
        return await self._request(
            "POST",
            f"/internal/v1/test-payments/{order_id}/confirm",
            json={"telegram_id": telegram_id},
        )

    async def _request(
        self, method: str, path: str, *, allow_not_found: bool = False, **kwargs
    ):
        try:
            response = await self.http.request(method, path, **kwargs)
        except httpx.RequestError as exc:
            raise BillingError("billing unavailable") from exc
        if allow_not_found and response.status_code == 404:
            return None
        if response.status_code >= 400:
            try:
                detail = response.json().get("detail")
            except (ValueError, AttributeError):
                detail = None
            message = str(detail or f"billing returned {response.status_code}")
            raise BillingError(message, status_code=response.status_code)
        return response.json()

    async def _admin_request(
        self, actor_telegram_id: int, method: str, path: str, **kwargs
    ):
        headers = dict(kwargs.pop("headers", {}))
        headers["X-Actor-Telegram-Id"] = str(actor_telegram_id)
        return await self._request(method, path, headers=headers, **kwargs)

    async def close(self) -> None:
        await self.http.aclose()

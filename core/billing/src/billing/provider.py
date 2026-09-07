from __future__ import annotations

import hashlib
import hmac
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Protocol

import httpx


class PaymentProviderError(RuntimeError):
    pass


@dataclass(frozen=True)
class PaymentSnapshot:
    payment_id: str
    status: str
    paid: bool
    amount_kopecks: int
    currency: str
    order_id: str | None
    checkout_url: str | None
    test: bool


@dataclass(frozen=True)
class RefundSnapshot:
    refund_id: str
    payment_id: str
    status: str
    amount_kopecks: int
    currency: str


class PaymentProvider(Protocol):
    name: str

    def create_payment(
        self,
        *,
        order_id: str,
        amount_kopecks: int,
        currency: str,
        description: str,
    ) -> PaymentSnapshot: ...

    def get_payment(self, payment_id: str) -> PaymentSnapshot: ...

    def get_refund(self, refund_id: str) -> RefundSnapshot: ...

    def close(self) -> None: ...


class TestProvider:
    __test__ = False
    name = "test"

    def __init__(self, public_url: str, signing_key: str) -> None:
        self.public_url = public_url.rstrip("/")
        self.signing_key = signing_key.encode()

    def payment_id(self, order_id: int | str) -> str:
        return f"test:{order_id}"

    def token(self, order_id: int | str) -> str:
        return hmac.new(
            self.signing_key, str(order_id).encode(), hashlib.sha256
        ).hexdigest()

    def checkout_url(self, order_id: int | str) -> str:
        return f"{self.public_url}/test-pay/{order_id}?token={self.token(order_id)}"

    def verify(self, order_id: int | str, token: str) -> bool:
        return hmac.compare_digest(token, self.token(order_id))

    def create_payment(
        self,
        *,
        order_id: str,
        amount_kopecks: int,
        currency: str,
        description: str,
    ) -> PaymentSnapshot:
        del description
        return PaymentSnapshot(
            payment_id=self.payment_id(order_id),
            status="pending",
            paid=False,
            amount_kopecks=amount_kopecks,
            currency=currency,
            order_id=order_id,
            checkout_url=self.checkout_url(order_id),
            test=True,
        )

    def get_payment(self, payment_id: str) -> PaymentSnapshot:
        if not payment_id.startswith("test:"):
            raise PaymentProviderError("unknown test payment")
        order_id = payment_id.removeprefix("test:")
        return self.create_payment(
            order_id=order_id,
            amount_kopecks=0,
            currency="RUB",
            description="",
        )

    def get_refund(self, refund_id: str) -> RefundSnapshot:
        raise PaymentProviderError(f"unknown test refund: {refund_id}")

    def close(self) -> None:
        pass


class YooKassaProvider:
    name = "yookassa"

    def __init__(
        self,
        *,
        shop_id: str,
        secret_key: str,
        return_url: str,
        api_url: str = "https://api.yookassa.ru/v3",
        timeout_seconds: float = 10,
        client: httpx.Client | None = None,
    ) -> None:
        self.return_url = return_url
        self.http = client or httpx.Client(
            base_url=api_url.rstrip("/"),
            auth=(shop_id, secret_key),
            headers={"User-Agent": "BALAGAN-Billing/0.1"},
            timeout=timeout_seconds,
        )
        self._owns_client = client is None

    def create_payment(
        self,
        *,
        order_id: str,
        amount_kopecks: int,
        currency: str,
        description: str,
    ) -> PaymentSnapshot:
        payload = {
            "amount": {
                "value": _format_amount(amount_kopecks),
                "currency": currency,
            },
            "capture": True,
            "confirmation": {
                "type": "redirect",
                "return_url": self.return_url,
            },
            "description": description[:128],
            "metadata": {"order_id": order_id},
        }
        return self._request(
            "POST",
            "/payments",
            headers={"Idempotence-Key": order_id},
            json=payload,
        )

    def get_payment(self, payment_id: str) -> PaymentSnapshot:
        return self._request("GET", f"/payments/{payment_id}")

    def get_refund(self, refund_id: str) -> RefundSnapshot:
        try:
            response = self.http.get(f"/refunds/{refund_id}")
        except httpx.RequestError as exc:
            raise PaymentProviderError("YooKassa is unavailable") from exc
        if response.status_code >= 400:
            raise PaymentProviderError(f"YooKassa returned HTTP {response.status_code}")
        try:
            payload = response.json()
            amount = payload["amount"]
            value = Decimal(str(amount["value"])) * 100
            if value != value.to_integral_value():
                raise ValueError("refund amount has sub-kopeck precision")
            return RefundSnapshot(
                refund_id=str(payload["id"]),
                payment_id=str(payload["payment_id"]),
                status=str(payload["status"]),
                amount_kopecks=int(value),
                currency=str(amount["currency"]),
            )
        except (KeyError, TypeError, ValueError, InvalidOperation) as exc:
            raise PaymentProviderError("YooKassa returned an invalid refund") from exc

    def _request(self, method: str, path: str, **kwargs) -> PaymentSnapshot:
        try:
            response = self.http.request(method, path, **kwargs)
        except httpx.RequestError as exc:
            raise PaymentProviderError("YooKassa is unavailable") from exc
        if response.status_code >= 400:
            try:
                body = response.json()
                code = body.get("code") or body.get("type")
            except (ValueError, AttributeError):
                code = None
            suffix = f" ({code})" if code else ""
            raise PaymentProviderError(
                f"YooKassa returned HTTP {response.status_code}{suffix}"
            )
        try:
            return _snapshot(response.json())
        except (KeyError, TypeError, ValueError, InvalidOperation) as exc:
            raise PaymentProviderError("YooKassa returned an invalid payment") from exc

    def close(self) -> None:
        if self._owns_client:
            self.http.close()


def _snapshot(payload: dict) -> PaymentSnapshot:
    amount = payload["amount"]
    value = Decimal(str(amount["value"]))
    kopecks = value * 100
    if kopecks != kopecks.to_integral_value():
        raise ValueError("payment amount has sub-kopeck precision")
    metadata = payload.get("metadata") or {}
    confirmation = payload.get("confirmation") or {}
    checkout_url = confirmation.get("confirmation_url")
    if checkout_url is not None and not str(checkout_url).startswith("https://"):
        raise ValueError("payment checkout URL must use HTTPS")
    return PaymentSnapshot(
        payment_id=str(payload["id"]),
        status=str(payload["status"]),
        paid=payload.get("paid") is True,
        amount_kopecks=int(kopecks),
        currency=str(amount["currency"]),
        order_id=(str(metadata["order_id"]) if metadata.get("order_id") else None),
        checkout_url=checkout_url,
        test=payload.get("test") is True,
    )


def _format_amount(amount_kopecks: int) -> str:
    if amount_kopecks <= 0:
        raise ValueError("payment amount must be positive")
    return f"{amount_kopecks // 100}.{amount_kopecks % 100:02d}"

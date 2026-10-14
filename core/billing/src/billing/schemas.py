from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class CustomerRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    telegram_id: int = Field(gt=0)
    username: str | None = None
    full_name: str | None = None
    ref_code: str | None = Field(default=None, max_length=64)


class PromoRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    telegram_id: int = Field(gt=0)
    promo_code: str = Field(min_length=3, max_length=64)


class PartnerRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    telegram_id: int | None = Field(default=None, gt=0)
    name: str = Field(min_length=1, max_length=128)
    ref_code: str = Field(min_length=3, max_length=64)
    promo_code: str | None = Field(default=None, min_length=3, max_length=64)


class PartnerToggleRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    is_active: bool


class DiscountPromoCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    code: str = Field(min_length=3, max_length=32)
    discount_percent: int = Field(ge=1, le=99)
    duration_hours: int = Field(ge=0, le=8_760)
    max_redemptions: int = Field(ge=1, le=1_000_000)


class DiscountPromoUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    discount_percent: int | None = Field(default=None, ge=1, le=99)
    duration_hours: int | None = Field(default=None, ge=0, le=8_760)
    max_redemptions: int | None = Field(default=None, ge=1, le=1_000_000)
    is_active: bool | None = None


class OrderRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    telegram_id: int = Field(gt=0)
    plan_code: str
    idempotency_key: str = Field(min_length=8, max_length=128)


class RenewalOrderRequest(OrderRequest):
    subscription_id: int = Field(gt=0)


class AckRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    notification_id: int


class TestPaymentRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    telegram_id: int = Field(gt=0)


class AdminGrantRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    actor_telegram_id: int = Field(gt=0)
    telegram_id: int = Field(gt=0)
    plan_code: str
    idempotency_key: str = Field(min_length=8, max_length=128)


class AdminRenewRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    actor_telegram_id: int = Field(gt=0)
    telegram_id: int = Field(gt=0)
    subscription_id: int = Field(gt=0)
    plan_code: str
    idempotency_key: str = Field(min_length=8, max_length=128)


class AdminSuspendRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    actor_telegram_id: int = Field(gt=0)


class AdminRefreshRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    scope: Literal["admins", "all"]


class AdminReissueRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    telegram_id: int = Field(gt=0)


class PlanResponse(BaseModel):
    code: str
    display_name: str
    access_tier: str
    duration_days: int
    price_rubles: int
    device_limit: int = 5


class OrderResponse(BaseModel):
    order_id: int
    status: str
    operation: str
    plan_code: str
    access_tier: str
    device_limit: int = 5
    amount_rubles: int
    base_amount_rubles: int
    discount_amount_rubles: int
    discount_promo_code: str | None = None
    currency: str
    checkout_url: str | None = None
    target_expires_at: datetime | None = None

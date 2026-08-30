from datetime import datetime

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
    commission_basis_points: int = Field(ge=0, le=10_000)
    commission_model: str = "recurring_percent"
    fixed_amount_kopecks: int | None = Field(default=None, ge=0)


class PartnerToggleRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    is_active: bool


class PartnerPayoutRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    amount_kopecks: int = Field(gt=0)
    idempotency_key: str = Field(min_length=8, max_length=128)
    comment: str | None = Field(default=None, max_length=512)


class OrderRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    telegram_id: int = Field(gt=0)
    plan_code: str
    idempotency_key: str = Field(min_length=8, max_length=128)


class AckRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    notification_id: str


class TestPaymentRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    telegram_id: int = Field(gt=0)


class AdminGrantRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    actor_telegram_id: int = Field(gt=0)
    telegram_id: int = Field(gt=0)
    plan_code: str
    idempotency_key: str = Field(min_length=8, max_length=128)


class AdminSuspendRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    actor_telegram_id: int = Field(gt=0)


class PlanResponse(BaseModel):
    code: str
    display_name: str
    access_tier: str
    duration_days: int
    price_kopecks: int


class OrderResponse(BaseModel):
    order_id: str
    status: str
    plan_code: str
    access_tier: str
    amount_kopecks: int
    currency: str
    checkout_url: str | None = None
    target_expires_at: datetime | None = None

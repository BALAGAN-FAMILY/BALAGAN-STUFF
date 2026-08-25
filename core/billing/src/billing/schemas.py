from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field


class CustomerRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    telegram_id: int = Field(gt=0)
    username: str | None = None
    full_name: str | None = None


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

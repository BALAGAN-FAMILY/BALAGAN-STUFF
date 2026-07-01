import uuid
from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field

from app.domain.enums import SubscriptionStatus


class ErrorResponse(BaseModel):
    code: str
    message: str


class ErrorEnvelope(BaseModel):
    error: ErrorResponse


class HealthResponse(BaseModel):
    status: str


class UserCreateRequest(BaseModel):
    telegram_id: int
    username: str | None = None
    full_name: str | None = None


class UserResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    telegram_id: int
    username: str | None
    full_name: str | None
    is_banned: bool
    created_at: datetime
    updated_at: datetime


class PlanResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    code: str
    display_name: str
    duration_days: int
    price_kopecks: int
    sort_order: int


class SubscriptionResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    user_id: uuid.UUID
    plan_id: uuid.UUID | None
    status: SubscriptionStatus
    started_at: datetime
    expires_at: datetime | None


class TokenResponse(BaseModel):
    token: str


class PaymentInitiateRequest(BaseModel):
    telegram_id: int
    plan_code: str


class PaymentInitiateResponse(BaseModel):
    payment_url: str
    payment_id: uuid.UUID
    inv_id: int


class RobokassaWebhookRequest(BaseModel):
    out_sum: str = Field(alias="OutSum")
    inv_id: int = Field(alias="InvId")
    signature: str = Field(alias="SignatureValue")


class RobokassaWebhookResponse(BaseModel):
    result: str

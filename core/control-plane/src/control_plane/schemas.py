from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


class CreateNodeRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(pattern=r"^[a-z0-9][a-z0-9.-]{2,62}$")
    pool: str | None = None


class NodeResponse(BaseModel):
    id: int
    name: str
    status: str
    role: Literal["vpn", "subscription_edge"] = "vpn"
    desired_revision: int
    applied_revision: int


class CreateUserRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    telegram_id: int | None = Field(default=None, gt=0)
    expires_at: datetime | None = None
    access_tier: Literal["standard", "regions"] = "regions"
    device_limit: int = Field(default=3, ge=1, le=10)
    labels: dict[str, str] = Field(default_factory=dict)


class UserResponse(BaseModel):
    account_id: int
    subscription_id: int
    # Deprecated compatibility alias: historically this was the access identity.
    user_id: int
    status: str
    generation: int
    access_tier: Literal["standard", "regions"] = "regions"
    expires_at: datetime | None
    subscription_url: str
    subscription_token: str | None = None
    device_blocked_at: datetime | None = None
    device_count: int = 0
    device_limit: int = 3
    device_limit_exceeded_at: datetime | None = None


class DeviceUsageRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    subscription_ids: list[int] = Field(min_length=1, max_length=100)


class CreateFamilySubscriptionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    label: str = Field(min_length=1, max_length=80)


class FamilySubscriptionResponse(BaseModel):
    subscription_id: int
    label: str
    status: str
    subscription_url: str | None


class BulkRefreshResponse(BaseModel):
    queued_users: int


class CreateRefreshJobRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    scope: Literal["admins", "all"]
    actor_telegram_id: int = Field(gt=0)
    admin_telegram_ids: list[int] = Field(default_factory=list, max_length=100)


class RefreshJobResponse(BaseModel):
    job_id: int
    scope: Literal["admins", "all"]
    status: Literal[
        "queued", "running", "waiting_nodes", "waiting_replica", "complete", "failed"
    ]
    total: int
    processed: int
    skipped: int
    node_commands_total: int
    node_commands_succeeded: int
    replica_confirmed: int
    failure_reason: str | None = None


class SetEntitlementRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    expires_at: datetime
    access_tier: Literal["standard", "regions"] = "regions"
    labels: dict[str, str] = Field(default_factory=dict)


class UnblockDevicesRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reset_devices: bool = True


class EnrollmentNode(BaseModel):
    requested_name: str = Field(pattern=r"^[a-z0-9][a-z0-9.-]{2,62}$")
    pool: str | None = None
    node_agent_version: str
    os: dict[str, str]


class EnrollmentRequest(BaseModel):
    model_config = ConfigDict(extra="allow")

    schema_version: str
    api_version: str
    message_id: str
    correlation_id: str | None = None
    timestamp: datetime
    enrollment_token: str = Field(min_length=32, max_length=512)
    request_nonce: str = Field(min_length=16, max_length=128)
    csr_pem: str = Field(min_length=64)
    node: EnrollmentNode


class CertificateRotationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    schema_version: Literal["1.0"] = "1.0"
    csr_pem: str = Field(min_length=64)


class EnrollmentTokenRequest(BaseModel):
    name: str = Field(pattern=r"^[a-z0-9][a-z0-9.-]{2,62}$")
    pool: str | None = None
    ttl_seconds: int = Field(default=900, ge=60, le=86_400)


class EnrollmentTokenResponse(BaseModel):
    token: str
    expires_at: datetime


class DesiredStateResponse(BaseModel):
    node_id: int
    desired_revision: int
    assignments: list[dict[str, Any]]

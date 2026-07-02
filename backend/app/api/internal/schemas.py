import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict

from app.domain.enums import JobOperation, JobStatus


class VpnNodeInternalResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    name: str
    display_name: str
    host: str
    xray_port: int
    panel_url: str
    panel_inbound_id: int
    reality_pbk: str
    reality_sid: str
    reality_sni: str
    reality_fp: str
    flow: str
    limit_ip: int


class ProvisioningJobResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    user_id: uuid.UUID
    node_id: uuid.UUID
    operation: JobOperation
    payload: dict
    status: JobStatus
    priority: int
    attempts: int
    max_attempts: int
    scheduled_at: datetime
    started_at: datetime | None
    completed_at: datetime | None
    error_message: str | None


class ProvisioningJobWithNodeResponse(BaseModel):
    job: ProvisioningJobResponse
    node: VpnNodeInternalResponse


class JobStatusUpdateRequest(BaseModel):
    status: Literal["in_progress", "completed", "failed", "cancelled"]
    error_message: str | None = None


class VpnClientInternalResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    user_id: uuid.UUID
    node_id: uuid.UUID
    xray_uuid: str
    xray_email: str
    is_enabled: bool
    expires_at: datetime | None
    last_synced_at: datetime | None


class VpnClientCreateRequest(BaseModel):
    user_id: uuid.UUID
    node_id: uuid.UUID
    xray_uuid: str
    xray_email: str
    is_enabled: bool = True
    expires_at: datetime | None = None


class VpnClientUpdateRequest(BaseModel):
    xray_uuid: str | None = None
    is_enabled: bool | None = None
    expires_at: datetime | None = None
    last_synced_at: datetime | None = None


class NodeBundleItem(BaseModel):
    display_name: str
    host: str
    xray_port: int
    reality_pbk: str
    reality_sid: str
    reality_sni: str
    reality_fp: str
    flow: str
    xray_uuid: str


class SubscriptionBundleResponse(BaseModel):
    user_id: str
    expires_at: datetime | None
    nodes: list[NodeBundleItem]


class JobCreateRequest(BaseModel):
    user_id: uuid.UUID
    node_id: uuid.UUID
    operation: Literal["create", "update_expiry", "enable", "disable", "delete", "sync"]
    payload: dict
    priority: int = 0


class StaleResetResponse(BaseModel):
    reset_count: int

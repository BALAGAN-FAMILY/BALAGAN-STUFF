import uuid

from fastapi import APIRouter

from app.api.internal.schemas import (
    JobCreateRequest,
    JobStatusUpdateRequest,
    ProvisioningJobResponse,
    ProvisioningJobWithNodeResponse,
    StaleResetResponse,
    VpnClientCreateRequest,
    VpnClientInternalResponse,
    VpnClientUpdateRequest,
    VpnNodeInternalResponse,
)
from app.api.service_deps import ProvisioningServiceDep
from app.domain.enums import JobOperation, JobStatus

router = APIRouter()


@router.get(
    "/jobs/pending",
    response_model=list[ProvisioningJobWithNodeResponse],
)
async def list_pending_jobs(
    provisioning_service: ProvisioningServiceDep,
    limit: int = 10,
) -> list[ProvisioningJobWithNodeResponse]:
    pairs = await provisioning_service.get_pending_jobs_with_nodes(limit=limit)
    return [
        ProvisioningJobWithNodeResponse(
            job=ProvisioningJobResponse.model_validate(job),
            node=VpnNodeInternalResponse.model_validate(node),
        )
        for job, node in pairs
    ]


@router.patch(
    "/jobs/{job_id}",
    response_model=ProvisioningJobResponse,
)
async def update_job_status(
    job_id: uuid.UUID,
    payload: JobStatusUpdateRequest,
    provisioning_service: ProvisioningServiceDep,
) -> object:
    status = JobStatus(payload.status)
    return await provisioning_service.update_job_status(
        job_id=job_id,
        status=status,
        error_message=payload.error_message,
    )


@router.get(
    "/vpn-clients/active",
    response_model=list[VpnClientInternalResponse],
)
async def list_active_vpn_clients(
    provisioning_service: ProvisioningServiceDep,
) -> list[object]:
    return await provisioning_service.list_active_clients()


@router.post(
    "/vpn-clients",
    response_model=VpnClientInternalResponse,
    status_code=201,
)
async def register_vpn_client(
    payload: VpnClientCreateRequest,
    provisioning_service: ProvisioningServiceDep,
) -> object:
    return await provisioning_service.register_vpn_client(
        user_id=payload.user_id,
        node_id=payload.node_id,
        xray_uuid=payload.xray_uuid,
        xray_email=payload.xray_email,
        is_enabled=payload.is_enabled,
        expires_at=payload.expires_at,
    )


@router.patch(
    "/vpn-clients/{client_id}",
    response_model=VpnClientInternalResponse,
)
async def update_vpn_client(
    client_id: uuid.UUID,
    payload: VpnClientUpdateRequest,
    provisioning_service: ProvisioningServiceDep,
) -> object:
    return await provisioning_service.update_vpn_client(
        client_id=client_id,
        xray_uuid=payload.xray_uuid,
        is_enabled=payload.is_enabled,
        expires_at=payload.expires_at,
        last_synced_at=payload.last_synced_at,
    )


@router.get(
    "/nodes",
    response_model=list[VpnNodeInternalResponse],
)
async def list_active_nodes(
    provisioning_service: ProvisioningServiceDep,
) -> list[object]:
    return await provisioning_service.list_active_nodes()


@router.post(
    "/jobs",
    response_model=ProvisioningJobResponse,
    status_code=201,
)
async def create_job(
    payload: JobCreateRequest,
    provisioning_service: ProvisioningServiceDep,
) -> object:
    return await provisioning_service.create_job(
        user_id=payload.user_id,
        node_id=payload.node_id,
        operation=JobOperation(payload.operation),
        payload=payload.payload,
        priority=payload.priority,
    )


@router.post(
    "/jobs/reset-stale",
    response_model=StaleResetResponse,
)
async def reset_stale_jobs(
    provisioning_service: ProvisioningServiceDep,
) -> dict:
    count = await provisioning_service.reset_stale()
    return {"reset_count": count}

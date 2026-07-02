import uuid
from datetime import datetime, timedelta, timezone

from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import ProvisioningJob, VpnClient, VpnNode
from app.db.repositories.provisioning_repo import ProvisioningRepository
from app.db.repositories.vpn_client_repo import VpnClientRepository
from app.db.repositories.vpn_node_repo import VpnNodeRepository
from app.domain.enums import JobOperation, JobStatus
from app.domain.exceptions import JobNotFoundError, VpnClientNotFoundError
from app.services._transaction import transaction


class ProvisioningService:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session
        self._node_repo = VpnNodeRepository(session)
        self._client_repo = VpnClientRepository(session)
        self._provisioning_repo = ProvisioningRepository(session)

    # ------------------------------------------------------------------
    # Job scheduling
    # ------------------------------------------------------------------

    async def schedule_all_nodes(
        self,
        user_id: uuid.UUID,
        expires_at: datetime | None,
        operation: JobOperation | None = None,
    ) -> list[ProvisioningJob]:
        async with transaction(self._session):
            nodes = await self._node_repo.list_active()
            jobs: list[ProvisioningJob] = []
            for node in nodes:
                client = await self._client_repo.get_for_user_node(user_id, node.id)
                resolved_operation = operation
                if resolved_operation is None:
                    resolved_operation = (
                        JobOperation.CREATE if client is None else JobOperation.UPDATE_EXPIRY
                    )

                pending_count = await self._provisioning_repo.count_pending_for_user_node(
                    user_id=user_id,
                    node_id=node.id,
                    operation=resolved_operation,
                )
                if pending_count > 0:
                    continue

                payload = {
                    "expires_at": expires_at.isoformat() if expires_at else None,
                    "xray_email": client.xray_email if client else f"{user_id}@balagan.vpn",
                }
                if client is not None:
                    payload["vpn_client_id"] = str(client.id)

                job = ProvisioningJob(
                    user_id=user_id,
                    node_id=node.id,
                    operation=resolved_operation,
                    payload=payload,
                )
                jobs.append(await self._provisioning_repo.save(job))
            return jobs

    async def reset_stale(self) -> int:
        async with transaction(self._session):
            stale_jobs = await self._provisioning_repo.list_stale()
            for job in stale_jobs:
                job.status = JobStatus.PENDING
                job.started_at = None
                await self._provisioning_repo.save(job)
            return len(stale_jobs)

    # ------------------------------------------------------------------
    # Job lifecycle (called by Provisioner via Internal API)
    # ------------------------------------------------------------------

    async def get_pending_jobs_with_nodes(
        self, limit: int = 10
    ) -> list[tuple[ProvisioningJob, VpnNode]]:
        jobs = await self._provisioning_repo.list_pending(limit=limit)
        result: list[tuple[ProvisioningJob, VpnNode]] = []
        for job in jobs:
            node = await self._node_repo.get(job.node_id)
            if node is not None:
                result.append((job, node))
        return result

    async def update_job_status(
        self,
        job_id: uuid.UUID,
        status: JobStatus,
        error_message: str | None = None,
    ) -> ProvisioningJob:
        async with transaction(self._session):
            job = await self._provisioning_repo.get(job_id)
            if job is None:
                raise JobNotFoundError(f"job id={job_id} not found")

            now = datetime.now(tz=timezone.utc)

            if status == JobStatus.IN_PROGRESS:
                job.status = JobStatus.IN_PROGRESS
                job.started_at = now
                job.attempts += 1
            elif status == JobStatus.COMPLETED:
                job.status = JobStatus.COMPLETED
                job.completed_at = now
            elif status == JobStatus.FAILED:
                job.error_message = error_message
                if job.attempts < job.max_attempts:
                    delay_minutes = 5 * (2 ** (job.attempts - 1))
                    job.status = JobStatus.PENDING
                    job.scheduled_at = now + timedelta(minutes=delay_minutes)
                    job.started_at = None
                else:
                    job.status = JobStatus.FAILED
            elif status == JobStatus.CANCELLED:
                job.status = JobStatus.CANCELLED

            return await self._provisioning_repo.save(job)

    # ------------------------------------------------------------------
    # VpnClient management (called by Provisioner via Internal API)
    # ------------------------------------------------------------------

    async def register_vpn_client(
        self,
        user_id: uuid.UUID,
        node_id: uuid.UUID,
        xray_uuid: str,
        xray_email: str,
        is_enabled: bool = True,
        expires_at: datetime | None = None,
    ) -> VpnClient:
        async with transaction(self._session):
            existing = await self._client_repo.get_for_user_node(user_id, node_id)
            if existing is not None:
                existing.xray_uuid = xray_uuid
                existing.is_enabled = is_enabled
                if expires_at is not None:
                    existing.expires_at = expires_at
                return await self._client_repo.save(existing)
            return await self._client_repo.save(
                VpnClient(
                    user_id=user_id,
                    node_id=node_id,
                    xray_uuid=xray_uuid,
                    xray_email=xray_email,
                    is_enabled=is_enabled,
                    expires_at=expires_at,
                )
            )

    async def update_vpn_client(
        self,
        client_id: uuid.UUID,
        *,
        xray_uuid: str | None = None,
        is_enabled: bool | None = None,
        expires_at: datetime | None = None,
        last_synced_at: datetime | None = None,
    ) -> VpnClient:
        async with transaction(self._session):
            client = await self._client_repo.get(client_id)
            if client is None:
                raise VpnClientNotFoundError(f"vpn_client id={client_id} not found")
            if xray_uuid is not None:
                client.xray_uuid = xray_uuid
            if is_enabled is not None:
                client.is_enabled = is_enabled
            if expires_at is not None:
                client.expires_at = expires_at
            if last_synced_at is not None:
                client.last_synced_at = last_synced_at
            return await self._client_repo.save(client)

    async def list_active_clients(self) -> list[VpnClient]:
        nodes = await self._node_repo.list_active()
        clients: list[VpnClient] = []
        for node in nodes:
            clients.extend(await self._client_repo.list_active_for_node(node.id))
        return clients

    async def list_active_nodes(self) -> list[VpnNode]:
        return await self._node_repo.list_active()

    async def create_job(
        self,
        user_id: uuid.UUID,
        node_id: uuid.UUID,
        operation: JobOperation,
        payload: dict,
        priority: int = 0,
    ) -> ProvisioningJob:
        async with transaction(self._session):
            pending_count = await self._provisioning_repo.count_pending_for_user_node(
                user_id=user_id,
                node_id=node_id,
                operation=operation,
            )
            if pending_count > 0:
                existing = await self._provisioning_repo.list_pending(limit=1)
                for j in existing:
                    if j.user_id == user_id and j.node_id == node_id and j.operation == operation:
                        return j
            job = ProvisioningJob(
                user_id=user_id,
                node_id=node_id,
                operation=operation,
                payload=payload,
                priority=priority,
            )
            return await self._provisioning_repo.save(job)


class ProvisionerService(ProvisioningService):
    pass

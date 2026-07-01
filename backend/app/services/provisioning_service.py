import uuid
from datetime import datetime

from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import ProvisioningJob
from app.db.repositories.provisioning_repo import ProvisioningRepository
from app.db.repositories.vpn_client_repo import VpnClientRepository
from app.db.repositories.vpn_node_repo import VpnNodeRepository
from app.domain.enums import JobOperation, JobStatus
from app.services._transaction import transaction


class ProvisioningService:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session
        self._node_repo = VpnNodeRepository(session)
        self._client_repo = VpnClientRepository(session)
        self._provisioning_repo = ProvisioningRepository(session)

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


class ProvisionerService(ProvisioningService):
    pass

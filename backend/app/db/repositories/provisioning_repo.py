import uuid
from datetime import datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import ProvisioningJob
from app.db.repositories.base import BaseRepository
from app.domain.enums import JobStatus

_STALE_THRESHOLD_MINUTES = 10


class ProvisioningRepository(BaseRepository[ProvisioningJob]):
    def __init__(self, session: AsyncSession) -> None:
        super().__init__(session, ProvisioningJob)

    async def list_pending(self, limit: int = 10) -> list[ProvisioningJob]:
        result = await self._session.execute(
            select(ProvisioningJob)
            .where(ProvisioningJob.status == JobStatus.PENDING)
            .where(ProvisioningJob.scheduled_at <= datetime.now(tz=timezone.utc))
            .order_by(ProvisioningJob.priority.desc(), ProvisioningJob.scheduled_at.asc())
            .limit(limit)
        )
        return list(result.scalars().all())

    async def list_stale(
        self, stale_minutes: int = _STALE_THRESHOLD_MINUTES
    ) -> list[ProvisioningJob]:
        """Задачи в статусе in_progress, зависшие после перезапуска Provisioner."""
        cutoff = datetime.now(tz=timezone.utc) - timedelta(minutes=stale_minutes)
        result = await self._session.execute(
            select(ProvisioningJob)
            .where(ProvisioningJob.status == JobStatus.IN_PROGRESS)
            .where(ProvisioningJob.started_at < cutoff)
        )
        return list(result.scalars().all())

    async def count_pending_for_user_node(
        self,
        user_id: uuid.UUID,
        node_id: uuid.UUID,
        operation: str,
    ) -> int:
        from sqlalchemy import func

        result = await self._session.execute(
            select(func.count())
            .select_from(ProvisioningJob)
            .where(ProvisioningJob.user_id == user_id)
            .where(ProvisioningJob.node_id == node_id)
            .where(ProvisioningJob.operation == operation)
            .where(ProvisioningJob.status == JobStatus.PENDING)
        )
        return result.scalar_one()

from sqlalchemy import select
from sqlalchemy.orm import Session

from packages.db.models import ProvisioningJob, ProvisioningJobStatus


class ProvisioningJobRepository:
    def __init__(self, session: Session) -> None:
        self._session = session

    def create(self, **kwargs) -> ProvisioningJob:
        job = ProvisioningJob(**kwargs)
        self._session.add(job)
        self._session.flush()
        return job

    def get_by_id(self, job_id: int) -> ProvisioningJob | None:
        return self._session.get(ProvisioningJob, job_id)

    def list(self) -> list[ProvisioningJob]:
        return list(self._session.scalars(select(ProvisioningJob).order_by(ProvisioningJob.id)))

    def update_status(
        self,
        job: ProvisioningJob,
        status: ProvisioningJobStatus,
    ) -> ProvisioningJob:
        job.status = status
        self._session.flush()
        return job

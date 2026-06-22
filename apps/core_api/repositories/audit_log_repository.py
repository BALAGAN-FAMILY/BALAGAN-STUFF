from sqlalchemy import select
from sqlalchemy.orm import Session

from packages.db.models import AuditLog


class AuditLogRepository:
    def __init__(self, session: Session) -> None:
        self._session = session

    def create(self, **kwargs) -> AuditLog:
        audit_log = AuditLog(**kwargs)
        self._session.add(audit_log)
        self._session.flush()
        return audit_log

    def get_by_id(self, audit_log_id: int) -> AuditLog | None:
        return self._session.get(AuditLog, audit_log_id)

    def list(self) -> list[AuditLog]:
        return list(self._session.scalars(select(AuditLog).order_by(AuditLog.id)))

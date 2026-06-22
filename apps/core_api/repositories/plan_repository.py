from sqlalchemy import select
from sqlalchemy.orm import Session

from packages.db.models import Plan


class PlanRepository:
    def __init__(self, session: Session) -> None:
        self._session = session

    def create(self, **kwargs) -> Plan:
        plan = Plan(**kwargs)
        self._session.add(plan)
        self._session.flush()
        return plan

    def get_by_id(self, plan_id: int) -> Plan | None:
        return self._session.get(Plan, plan_id)

    def get_by_code(self, code: str) -> Plan | None:
        query = select(Plan).where(Plan.code == code)
        return self._session.scalar(query)

    def list(self) -> list[Plan]:
        return list(self._session.scalars(select(Plan).order_by(Plan.id)))

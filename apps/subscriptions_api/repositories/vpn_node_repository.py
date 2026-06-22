from sqlalchemy import select
from sqlalchemy.orm import Session

from packages.db.models import VpnNode


class VpnNodeRepository:
    def __init__(self, session: Session) -> None:
        self._session = session

    def create(self, **kwargs) -> VpnNode:
        node = VpnNode(**kwargs)
        self._session.add(node)
        self._session.flush()
        return node

    def get_by_id(self, node_id: int) -> VpnNode | None:
        return self._session.get(VpnNode, node_id)

    def get_by_code(self, code: str) -> VpnNode | None:
        query = select(VpnNode).where(VpnNode.code == code)
        return self._session.scalar(query)

    def list(self) -> list[VpnNode]:
        return list(self._session.scalars(select(VpnNode).order_by(VpnNode.id)))

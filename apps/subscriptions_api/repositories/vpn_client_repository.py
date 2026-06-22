from sqlalchemy import select
from sqlalchemy.orm import Session

from packages.db.models import VpnClient, VpnClientStatus


class VpnClientRepository:
    def __init__(self, session: Session) -> None:
        self._session = session

    def create(self, **kwargs) -> VpnClient:
        client = VpnClient(**kwargs)
        self._session.add(client)
        self._session.flush()
        return client

    def get_by_id(self, client_id: int) -> VpnClient | None:
        return self._session.get(VpnClient, client_id)

    def get_by_client_uuid(self, client_uuid: str) -> VpnClient | None:
        query = select(VpnClient).where(VpnClient.client_uuid == client_uuid)
        return self._session.scalar(query)

    def list(self) -> list[VpnClient]:
        return list(self._session.scalars(select(VpnClient).order_by(VpnClient.id)))

    def update_status(self, client: VpnClient, status: VpnClientStatus) -> VpnClient:
        client.status = status
        self._session.flush()
        return client

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import VpnNode
from app.db.repositories.base import BaseRepository


class VpnNodeRepository(BaseRepository[VpnNode]):
    def __init__(self, session: AsyncSession) -> None:
        super().__init__(session, VpnNode)

    async def list_active(self) -> list[VpnNode]:
        result = await self._session.execute(
            select(VpnNode).where(VpnNode.is_active.is_(True)).order_by(VpnNode.name)
        )
        return list(result.scalars().all())

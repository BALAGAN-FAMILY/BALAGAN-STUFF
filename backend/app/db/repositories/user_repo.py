from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import User
from app.db.repositories.base import BaseRepository


class UserRepository(BaseRepository[User]):
    def __init__(self, session: AsyncSession) -> None:
        super().__init__(session, User)

    async def get_by_telegram_id(self, telegram_id: int) -> User | None:
        result = await self._session.execute(
            select(User).where(User.telegram_id == telegram_id)
        )
        return result.scalar_one_or_none()

    async def count(self) -> int:
        result = await self._session.execute(
            select(func.count()).select_from(User)
        )
        return result.scalar_one()

    async def upsert(
        self,
        telegram_id: int,
        username: str | None,
        full_name: str | None,
    ) -> User:
        stmt = (
            insert(User)
            .values(telegram_id=telegram_id, username=username, full_name=full_name)
            .on_conflict_do_update(
                index_elements=["telegram_id"],
                set_={
                    "username": username,
                    "full_name": full_name,
                    "updated_at": func.now(),
                },
            )
        )
        await self._session.execute(stmt)
        await self._session.flush()
        # populate_existing=True принудительно обновляет атрибуты из DB,
        # игнорируя закэшированный объект в identity map после ON CONFLICT UPDATE.
        result = await self._session.execute(
            select(User)
            .where(User.telegram_id == telegram_id)
            .execution_options(populate_existing=True)
        )
        return result.scalar_one()  # type: ignore[return-value]

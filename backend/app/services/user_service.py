import uuid
from datetime import datetime, timezone

from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import User
from app.db.repositories.user_repo import UserRepository
from app.domain.exceptions import UserNotFoundError
from app.services._transaction import transaction


class UserService:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session
        self._user_repo = UserRepository(session)

    async def upsert(
        self,
        telegram_id: int,
        username: str | None,
        full_name: str | None,
    ) -> User:
        async with transaction(self._session):
            return await self._user_repo.upsert(telegram_id, username, full_name)

    async def get_by_telegram_id(self, telegram_id: int) -> User | None:
        return await self._user_repo.get_by_telegram_id(telegram_id)

    async def get_by_telegram_id_or_raise(self, telegram_id: int) -> User:
        user = await self.get_by_telegram_id(telegram_id)
        if user is None:
            raise UserNotFoundError(f"user with telegram_id={telegram_id} not found")
        return user

    async def ban(self, user_id: uuid.UUID) -> User:
        async with transaction(self._session):
            user = await self._user_repo.get(user_id)
            if user is None:
                raise UserNotFoundError(f"user id={user_id} not found")
            user.is_banned = True
            user.updated_at = datetime.now(tz=timezone.utc)
            return await self._user_repo.save(user)

    async def unban(self, user_id: uuid.UUID) -> User:
        async with transaction(self._session):
            user = await self._user_repo.get(user_id)
            if user is None:
                raise UserNotFoundError(f"user id={user_id} not found")
            user.is_banned = False
            user.updated_at = datetime.now(tz=timezone.utc)
            return await self._user_repo.save(user)

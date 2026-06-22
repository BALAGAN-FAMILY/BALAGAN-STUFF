from sqlalchemy import select
from sqlalchemy.orm import Session

from packages.db.models import User


class UserRepository:
    def __init__(self, session: Session) -> None:
        self._session = session

    def create(self, **kwargs) -> User:
        user = User(**kwargs)
        self._session.add(user)
        self._session.flush()
        return user

    def get_by_id(self, user_id: int) -> User | None:
        return self._session.get(User, user_id)

    def get_by_telegram_id(self, telegram_id: int) -> User | None:
        query = select(User).where(User.telegram_id == telegram_id)
        return self._session.scalar(query)

    def list(self) -> list[User]:
        return list(self._session.scalars(select(User).order_by(User.id)))

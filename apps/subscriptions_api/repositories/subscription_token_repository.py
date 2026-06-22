from sqlalchemy import select
from sqlalchemy.orm import Session

from packages.db.models import SubscriptionToken, SubscriptionTokenStatus


class SubscriptionTokenRepository:
    def __init__(self, session: Session) -> None:
        self._session = session

    def create(self, **kwargs) -> SubscriptionToken:
        token = SubscriptionToken(**kwargs)
        self._session.add(token)
        self._session.flush()
        return token

    def get_by_id(self, token_id: int) -> SubscriptionToken | None:
        return self._session.get(SubscriptionToken, token_id)

    def get_by_token_hash(self, token_hash: str) -> SubscriptionToken | None:
        query = select(SubscriptionToken).where(SubscriptionToken.token_hash == token_hash)
        return self._session.scalar(query)

    def list(self) -> list[SubscriptionToken]:
        return list(self._session.scalars(select(SubscriptionToken).order_by(SubscriptionToken.id)))

    def update_status(
        self,
        token: SubscriptionToken,
        status: SubscriptionTokenStatus,
    ) -> SubscriptionToken:
        token.status = status
        self._session.flush()
        return token

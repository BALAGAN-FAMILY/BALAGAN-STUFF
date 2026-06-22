from sqlalchemy import select
from sqlalchemy.orm import Session

from packages.db.models import Subscription, SubscriptionStatus


class SubscriptionRepository:
    def __init__(self, session: Session) -> None:
        self._session = session

    def create(self, **kwargs) -> Subscription:
        subscription = Subscription(**kwargs)
        self._session.add(subscription)
        self._session.flush()
        return subscription

    def get_by_id(self, subscription_id: int) -> Subscription | None:
        return self._session.get(Subscription, subscription_id)

    def list(self) -> list[Subscription]:
        return list(self._session.scalars(select(Subscription).order_by(Subscription.id)))

    def update_status(self, subscription: Subscription, status: SubscriptionStatus) -> Subscription:
        subscription.status = status
        self._session.flush()
        return subscription

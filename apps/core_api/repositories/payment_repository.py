from datetime import datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from packages.db.models import Payment, PaymentEvent, PaymentStatus


class PaymentRepository:
    def __init__(self, session: Session) -> None:
        self._session = session

    def create(self, **kwargs) -> Payment:
        payment = Payment(**kwargs)
        self._session.add(payment)
        self._session.flush()
        return payment

    def get_by_id(self, payment_id: int) -> Payment | None:
        return self._session.get(Payment, payment_id)

    def get_by_idempotency_key(self, idempotency_key: str) -> Payment | None:
        query = select(Payment).where(Payment.idempotency_key == idempotency_key)
        return self._session.scalar(query)

    def list(self) -> list[Payment]:
        return list(self._session.scalars(select(Payment).order_by(Payment.id)))

    def update_status(
        self,
        payment: Payment,
        status: PaymentStatus,
        *,
        paid_at: datetime | None = None,
    ) -> Payment:
        payment.status = status
        payment.paid_at = paid_at
        self._session.flush()
        return payment

    def create_event(self, **kwargs: Any) -> PaymentEvent:
        event = PaymentEvent(**kwargs)
        self._session.add(event)
        self._session.flush()
        return event

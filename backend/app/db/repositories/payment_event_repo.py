import uuid
from typing import Any

from sqlalchemy import exists, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import PaymentEvent
from app.db.repositories.base import BaseRepository


class PaymentEventRepository(BaseRepository[PaymentEvent]):
    def __init__(self, session: AsyncSession) -> None:
        super().__init__(session, PaymentEvent)

    async def exists_by_provider_event(
        self, provider: str, provider_event_id: str
    ) -> bool:
        result = await self._session.execute(
            select(
                exists().where(
                    PaymentEvent.provider == provider,
                    PaymentEvent.provider_event_id == provider_event_id,
                )
            )
        )
        return bool(result.scalar())

    async def create(
        self,
        payment_id: uuid.UUID | None,
        provider: str,
        event_type: str,
        provider_event_id: str | None,
        raw_payload: dict[str, Any],
    ) -> PaymentEvent:
        event = PaymentEvent(
            payment_id=payment_id,
            provider=provider,
            event_type=event_type,
            provider_event_id=provider_event_id,
            raw_payload=raw_payload,
        )
        return await self.save(event)

import uuid
from datetime import datetime, timedelta, timezone

from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Plan, Subscription
from app.db.repositories.audit_log_repo import AuditLogRepository
from app.db.repositories.subscription_repo import SubscriptionRepository
from app.domain.enums import JobOperation, SubscriptionStatus
from app.services._transaction import transaction


class SubscriptionService:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session
        self._subscription_repo = SubscriptionRepository(session)
        self._audit_log_repo = AuditLogRepository(session)

    async def activate_or_extend(self, user_id: uuid.UUID, plan: Plan) -> Subscription:
        async with transaction(self._session):
            now = datetime.now(tz=timezone.utc)
            current = await self._subscription_repo.get_active_for_user(user_id)
            if current is None:
                subscription = Subscription(
                    user_id=user_id,
                    plan_id=plan.id,
                    status=SubscriptionStatus.ACTIVE,
                    started_at=now,
                    expires_at=now + timedelta(days=plan.duration_days),
                )
                return await self._subscription_repo.save(subscription)

            base = current.expires_at if current.expires_at and current.expires_at > now else now
            current.plan_id = plan.id
            current.expires_at = base + timedelta(days=plan.duration_days)
            current.updated_at = now
            return await self._subscription_repo.save(current)

    async def get_active(self, user_id: uuid.UUID) -> Subscription | None:
        return await self._subscription_repo.get_active_for_user(user_id)

    async def expire_batch(self) -> int:
        from app.services.provisioning_service import ProvisioningService

        async with transaction(self._session):
            expired = await self._subscription_repo.list_expired_due()
            now = datetime.now(tz=timezone.utc)
            provisioning_service = ProvisioningService(self._session)

            for subscription in expired:
                subscription.status = SubscriptionStatus.EXPIRED
                subscription.updated_at = now
                await self._subscription_repo.save(subscription)
                await provisioning_service.schedule_all_nodes(
                    subscription.user_id,
                    expires_at=subscription.expires_at,
                    operation=JobOperation.DISABLE,
                )
                await self._audit_log_repo.create(
                    actor="system",
                    action="subscription.expired",
                    entity_type="subscription",
                    entity_id=subscription.id,
                    meta={"user_id": str(subscription.user_id)},
                )

            return len(expired)

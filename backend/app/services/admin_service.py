"""Сервис для административных операций (вызывается только из admin-роутера)."""
import uuid
from datetime import datetime, timedelta, timezone

from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Subscription
from app.db.repositories.payment_repo import PaymentRepository
from app.db.repositories.subscription_repo import SubscriptionRepository
from app.db.repositories.user_repo import UserRepository
from app.domain.enums import JobOperation, SubscriptionStatus
from app.domain.exceptions import UserNotFoundError
from app.services._transaction import transaction


class AdminService:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session
        self._user_repo = UserRepository(session)
        self._subscription_repo = SubscriptionRepository(session)
        self._payment_repo = PaymentRepository(session)

    async def get_stats(self) -> dict:
        user_count = await self._user_repo.count()
        active_subscriptions = await self._subscription_repo.count_active()
        return {
            "user_count": user_count,
            "active_subscription_count": active_subscriptions,
        }

    async def grant_subscription(self, telegram_id: int, days: int) -> Subscription:
        async with transaction(self._session):
            user = await self._user_repo.get_by_telegram_id(telegram_id)
            if user is None:
                raise UserNotFoundError(f"user telegram_id={telegram_id} not found")

            now = datetime.now(tz=timezone.utc)
            current = await self._subscription_repo.get_active_for_user(user.id)

            from app.services.provisioning_service import ProvisioningService

            if current is None:
                subscription = Subscription(
                    user_id=user.id,
                    plan_id=None,
                    status=SubscriptionStatus.ACTIVE,
                    started_at=now,
                    expires_at=now + timedelta(days=days),
                )
                subscription = await self._subscription_repo.save(subscription)
            else:
                base = (
                    current.expires_at
                    if current.expires_at and current.expires_at > now
                    else now
                )
                current.expires_at = base + timedelta(days=days)
                current.updated_at = now
                subscription = await self._subscription_repo.save(current)

            prov = ProvisioningService(self._session)
            await prov.schedule_all_nodes(
                user.id,
                expires_at=subscription.expires_at,
                operation=JobOperation.CREATE if current is None else JobOperation.UPDATE_EXPIRY,
            )
            return subscription

    async def ban_user(self, telegram_id: int) -> None:
        async with transaction(self._session):
            user = await self._user_repo.get_by_telegram_id(telegram_id)
            if user is None:
                raise UserNotFoundError(f"user telegram_id={telegram_id} not found")
            user.is_banned = True
            user.updated_at = datetime.now(tz=timezone.utc)
            await self._user_repo.save(user)

            from app.services.provisioning_service import ProvisioningService

            prov = ProvisioningService(self._session)
            await prov.schedule_all_nodes(
                user.id,
                expires_at=None,
                operation=JobOperation.DISABLE,
            )

    async def unban_user(self, telegram_id: int) -> None:
        async with transaction(self._session):
            user = await self._user_repo.get_by_telegram_id(telegram_id)
            if user is None:
                raise UserNotFoundError(f"user telegram_id={telegram_id} not found")
            user.is_banned = False
            user.updated_at = datetime.now(tz=timezone.utc)
            await self._user_repo.save(user)

            sub = await self._subscription_repo.get_active_for_user(user.id)
            if sub:
                from app.services.provisioning_service import ProvisioningService

                prov = ProvisioningService(self._session)
                await prov.schedule_all_nodes(
                    user.id,
                    expires_at=sub.expires_at,
                    operation=JobOperation.ENABLE,
                )

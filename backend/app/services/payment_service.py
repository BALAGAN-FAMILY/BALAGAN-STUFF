import uuid
from datetime import datetime, timezone

from sqlalchemy.ext.asyncio import AsyncSession

from app.adapters.robokassa import build_invoice_url, verify_webhook_signature
from app.config import Settings, get_settings
from app.db.models import Payment
from app.db.repositories.audit_log_repo import AuditLogRepository
from app.db.repositories.payment_event_repo import PaymentEventRepository
from app.db.repositories.payment_repo import PaymentRepository
from app.db.repositories.plan_repo import PlanRepository
from app.domain.enums import PaymentProvider, PaymentStatus
from app.domain.exceptions import PaymentNotFoundError, UserBannedError
from app.services._transaction import transaction
from app.services.plan_service import PlanService
from app.services.provisioning_service import ProvisioningService
from app.services.subscription_service import SubscriptionService
from app.services.token_service import TokenService
from app.services.user_service import UserService


class PaymentService:
    def __init__(self, session: AsyncSession, settings: Settings | None = None) -> None:
        self._session = session
        self._settings = settings or get_settings()
        self._payment_repo = PaymentRepository(session)
        self._payment_event_repo = PaymentEventRepository(session)
        self._audit_log_repo = AuditLogRepository(session)

    async def initiate(self, telegram_id: int, plan_code: str) -> dict[str, object]:
        async with transaction(self._session):
            user = await UserService(self._session).get_by_telegram_id_or_raise(telegram_id)
            if user.is_banned:
                raise UserBannedError(f"user id={user.id} is banned")

            plan = await PlanService(self._session).get_by_code(plan_code)
            payment = await self._payment_repo.get_pending_for_user_plan(user.id, plan.id)
            if payment is None:
                payment = Payment(
                    user_id=user.id,
                    plan_id=plan.id,
                    provider=PaymentProvider.ROBOKASSA,
                    status=PaymentStatus.PENDING,
                    amount_kopecks=plan.price_kopecks,
                    idempotency_key=str(uuid.uuid4()),
                )
                payment = await self._payment_repo.save(payment)

            payment_url = self._build_payment_url(payment, plan.display_name)
            return {
                "payment_url": payment_url,
                "payment_id": payment.id,
                "inv_id": payment.inv_id,
            }

    async def process_robokassa_webhook(
        self,
        out_sum: str,
        inv_id: int,
        signature: str,
        raw_payload: dict[str, object] | None = None,
    ) -> str:
        verify_webhook_signature(
            out_sum=out_sum,
            inv_id=inv_id,
            signature=signature,
            password2=self._settings.robokassa_password2,
        )

        async with transaction(self._session):
            event_id = str(inv_id)
            if await self._payment_event_repo.exists_by_provider_event(
                PaymentProvider.ROBOKASSA.value, event_id
            ):
                return f"OK{inv_id}"

            payment = await self._payment_repo.get_by_inv_id(inv_id)
            if payment is None:
                raise PaymentNotFoundError(f"payment inv_id={inv_id} not found")

            await self._payment_event_repo.create(
                payment_id=payment.id,
                provider=PaymentProvider.ROBOKASSA.value,
                event_type="payment.success",
                provider_event_id=event_id,
                raw_payload=raw_payload or {"OutSum": out_sum, "InvId": inv_id},
            )

            if payment.status == PaymentStatus.COMPLETED:
                return f"OK{inv_id}"

            payment.status = PaymentStatus.COMPLETED
            payment.completed_at = datetime.now(tz=timezone.utc)

            plan = await PlanRepository(self._session).get(payment.plan_id)
            if plan is None:
                raise PaymentNotFoundError(f"payment plan id={payment.plan_id} not found")
            return await self._complete_payment(payment, plan, inv_id)

    async def complete_admin_grant(
        self,
        user_id: uuid.UUID,
        plan_code: str,
    ) -> Payment:
        async with transaction(self._session):
            plan = await PlanService(self._session).get_by_code(plan_code)
            payment = Payment(
                user_id=user_id,
                plan_id=plan.id,
                provider=PaymentProvider.ADMIN_GRANT,
                status=PaymentStatus.COMPLETED,
                amount_kopecks=0,
                idempotency_key=f"admin_{uuid.uuid4()}",
                completed_at=datetime.now(tz=timezone.utc),
            )
            payment = await self._payment_repo.save(payment)
            subscription = await SubscriptionService(self._session).activate_or_extend(
                user_id, plan
            )
            payment.subscription_id = subscription.id
            await self._payment_repo.save(payment)
            await TokenService(self._session).get_or_create(user_id)
            await ProvisioningService(self._session).schedule_all_nodes(
                user_id, subscription.expires_at
            )
            return payment

    def _build_payment_url(self, payment: Payment, plan_name: str) -> str:
        return build_invoice_url(
            merchant_login=self._settings.robokassa_merchant_login,
            password1=self._settings.robokassa_password1,
            inv_id=payment.inv_id,
            amount_kopecks=payment.amount_kopecks,
            description=f"BALAGAN VPN: {plan_name}",
            test_mode=self._settings.robokassa_test_mode,
        )

    async def _complete_payment(self, payment: Payment, plan, inv_id: int) -> str:
        payment = await self._payment_repo.save(payment)
        subscription = await SubscriptionService(self._session).activate_or_extend(
            payment.user_id, plan
        )
        payment.subscription_id = subscription.id
        await self._payment_repo.save(payment)
        await TokenService(self._session).get_or_create(payment.user_id)
        await ProvisioningService(self._session).schedule_all_nodes(
            payment.user_id, subscription.expires_at
        )
        await self._audit_log_repo.create(
            actor="system",
            action="payment.completed",
            entity_type="payment",
            entity_id=payment.id,
            meta={"user_id": str(payment.user_id), "inv_id": inv_id},
        )
        return f"OK{inv_id}"

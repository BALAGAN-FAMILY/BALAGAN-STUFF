from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta

from sqlalchemy import func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from .core_client import CoreClient
from .models import (
    AdminAction,
    Customer,
    Notification,
    Order,
    PaymentEvent,
    Plan,
    ProvisionJob,
    now_utc,
)
from .provider import TestProvider


class BillingError(RuntimeError):
    pass


class BillingService:
    def __init__(self, session: Session, provider: TestProvider) -> None:
        self.session = session
        self.provider = provider

    def upsert_customer(
        self, telegram_id: int, username: str | None, full_name: str | None
    ) -> Customer:
        customer = self.session.scalar(
            select(Customer).where(Customer.telegram_id == telegram_id)
        )
        if customer is None:
            customer = Customer(telegram_id=telegram_id)
            self.session.add(customer)
        if username is not None:
            customer.username = username
        if full_name is not None:
            customer.full_name = full_name
        self.session.commit()
        return customer

    def create_order(
        self, telegram_id: int, plan_code: str, idempotency_key: str
    ) -> tuple[Order, str]:
        customer = self.session.scalar(
            select(Customer).where(Customer.telegram_id == telegram_id)
        )
        if customer is None:
            raise BillingError("customer not found")
        previous = self.session.scalar(
            select(Order).where(
                Order.customer_id == customer.id,
                Order.idempotency_key == idempotency_key,
            )
        )
        if previous is not None:
            return previous, self.provider.checkout_url(previous.id)
        plan = self.session.get(Plan, plan_code)
        if plan is None or not plan.active:
            raise BillingError("plan not found")
        order = Order(
            customer_id=customer.id,
            idempotency_key=idempotency_key,
            plan_code=plan.code,
            duration_days=plan.duration_days,
            amount_kopecks=plan.price_kopecks,
            provider="test",
            provider_payment_id=None,
        )
        self.session.add(order)
        self.session.flush()
        order.provider_payment_id = self.provider.payment_id(order.id)
        self.session.commit()
        return order, self.provider.checkout_url(order.id)

    def confirm_test_payment(self, order_id: str, token: str) -> Order:
        if not self.provider.verify(order_id, token):
            raise BillingError("invalid payment signature")
        order = self.session.get(Order, order_id)
        if order is None:
            raise BillingError("order not found")
        if order.status in {"paid", "provisioning", "retry_wait", "active"}:
            return order
        customer = self.session.scalar(
            select(Customer)
            .where(Customer.id == order.customer_id)
            .with_for_update()
        )
        if customer is None:
            raise BillingError("customer not found")
        event_id = f"test:{order.id}:succeeded"
        event = PaymentEvent(
            order_id=order.id,
            provider="test",
            provider_event_id=event_id,
            event_type="payment.succeeded",
        )
        self.session.add(event)
        moment = now_utc()
        reserved = _aware(
            self.session.scalar(
                select(func.max(Order.target_expires_at)).where(
                    Order.customer_id == customer.id,
                    Order.id != order.id,
                    Order.status.in_(
                        ["paid", "provisioning", "retry_wait", "active"]
                    ),
                )
            )
        )
        bases = [moment]
        for candidate in (customer.entitlement_expires_at, reserved):
            aware = _aware(candidate)
            if aware is not None:
                bases.append(aware)
        order.target_expires_at = max(bases) + timedelta(days=order.duration_days)
        order.status = "paid"
        self.session.add(ProvisionJob(order_id=order.id))
        try:
            self.session.commit()
        except IntegrityError:
            self.session.rollback()
            return self.session.get(Order, order_id)  # type: ignore[return-value]
        return order

    def list_notifications(self, limit: int = 50) -> list[Notification]:
        return list(
            self.session.scalars(
                select(Notification)
                .where(Notification.status == "pending")
                .order_by(Notification.created_at)
                .limit(limit)
            )
        )

    def acknowledge_notification(self, notification_id: str) -> None:
        item = self.session.get(Notification, notification_id)
        if item is None:
            raise BillingError("notification not found")
        item.status = "sent"
        self.session.commit()

    def admin_stats(self) -> dict[str, int]:
        moment = now_utc()
        return {
            "customers": self.session.scalar(select(func.count(Customer.id))) or 0,
            "active_entitlements": self.session.scalar(
                select(func.count(Customer.id)).where(
                    Customer.entitlement_status == "active",
                    Customer.entitlement_expires_at > moment,
                )
            )
            or 0,
            "provisioning": self.session.scalar(
                select(func.count(ProvisionJob.order_id)).where(
                    ProvisionJob.status.in_(["pending", "provisioning"])
                )
            )
            or 0,
            "retry_wait": self.session.scalar(
                select(func.count(ProvisionJob.order_id)).where(
                    ProvisionJob.status == "retry_wait"
                )
            )
            or 0,
        }

    def find_customer(self, query: str) -> Customer | None:
        normalized = query.strip().removeprefix("@").lower()
        if not normalized:
            return None
        conditions = [func.lower(Customer.username) == normalized]
        try:
            telegram_id = int(normalized)
        except ValueError:
            pass
        else:
            conditions.append(Customer.telegram_id == telegram_id)
        return self.session.scalar(select(Customer).where(or_(*conditions)))

    def record_admin_action(
        self,
        *,
        actor_telegram_id: int,
        target_telegram_id: int,
        action: str,
        reference_id: str | None = None,
        details: str | None = None,
        once: bool = False,
    ) -> None:
        if once and reference_id is not None:
            previous = self.session.scalar(
                select(AdminAction).where(
                    AdminAction.action == action,
                    AdminAction.reference_id == reference_id,
                )
            )
            if previous is not None:
                return
        self.session.add(
            AdminAction(
                actor_telegram_id=actor_telegram_id,
                target_telegram_id=target_telegram_id,
                action=action,
                reference_id=reference_id,
                details=details,
            )
        )
        self.session.commit()

    def list_admin_actions(self, limit: int = 10) -> list[AdminAction]:
        return list(
            self.session.scalars(
                select(AdminAction)
                .order_by(AdminAction.created_at.desc())
                .limit(limit)
            )
        )

    def suspend_customer(
        self, customer: Customer, core: CoreClient, *, actor_telegram_id: int
    ) -> Customer:
        if customer.core_user_id is None:
            raise BillingError("customer has no Core user")
        core.suspend_user(user_id=customer.core_user_id)
        customer.entitlement_status = "suspended"
        self.session.add(
            AdminAction(
                actor_telegram_id=actor_telegram_id,
                target_telegram_id=customer.telegram_id,
                action="entitlement.suspend",
                reference_id=customer.core_user_id,
            )
        )
        self.session.commit()
        return customer


def process_one_job(
    session_factory: sessionmaker[Session], core: CoreClient
) -> bool:
    with session_factory() as session:
        now = now_utc()
        job = session.scalar(
            select(ProvisionJob)
            .where(
                ProvisionJob.status.in_(["pending", "provisioning", "retry_wait"]),
                ProvisionJob.available_at <= now,
            )
            .order_by(ProvisionJob.available_at)
        )
        if job is None:
            return False
        order = session.get(Order, job.order_id)
        if order is None or order.target_expires_at is None:
            job.status = "failed"
            job.last_error = "invalid order"
            session.commit()
            return True
        customer = session.get(Customer, order.customer_id)
        if customer is None:
            job.status = "failed"
            job.last_error = "customer not found"
            session.commit()
            return True
        order.status = "provisioning"
        job.status = "provisioning"
        session.commit()
        try:
            current_expiry = _aware(customer.entitlement_expires_at)
            if current_expiry is None:
                target = max(_aware(order.target_expires_at) or now_utc(), now_utc())
            else:
                target = max(current_expiry, now_utc()) + timedelta(
                    days=order.duration_days
                )
            order.target_expires_at = target
            if customer.core_user_id is None:
                core_user = core.create_user(
                    order_id=order.id,
                    telegram_id=customer.telegram_id,
                    expires_at=target,
                )
                customer.core_user_id = core_user.user_id
                customer.subscription_url = core_user.subscription_url
            else:
                core_user = core.set_entitlement(
                    user_id=customer.core_user_id,
                    order_id=order.id,
                    expires_at=target,
                )
                customer.subscription_url = core_user.subscription_url
            customer.entitlement_expires_at = target
            customer.entitlement_status = "active"
            order.status = "active"
            order.last_error = None
            job.status = "done"
            job.last_error = None
            session.add(
                Notification(
                    telegram_id=customer.telegram_id,
                    kind="entitlement.active",
                    payload=json.dumps(
                        {
                            "order_id": order.id,
                            "plan_code": order.plan_code,
                            "expires_at": target.isoformat(),
                            "subscription_url": customer.subscription_url,
                        },
                        separators=(",", ":"),
                    ),
                )
            )
            session.commit()
        except Exception as exc:
            session.rollback()
            order = session.get(Order, job.order_id)
            job = session.get(ProvisionJob, job.order_id)
            if order is None or job is None:
                raise
            job.attempt_count += 1
            job.status = "retry_wait"
            job.last_error = type(exc).__name__
            job.available_at = now_utc() + timedelta(
                seconds=min(300, 2 ** min(job.attempt_count, 8))
            )
            order.status = "retry_wait"
            order.last_error = type(exc).__name__
            session.commit()
        return True


def _aware(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    return value if value.tzinfo else value.replace(tzinfo=UTC)

from __future__ import annotations

import json
import re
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
    Partner,
    PartnerTransaction,
    PaymentEvent,
    Plan,
    ProvisionJob,
    now_utc,
)
from .provider import (
    PaymentProvider,
    PaymentProviderError,
    PaymentSnapshot,
    RefundSnapshot,
    TestProvider,
)


class BillingError(RuntimeError):
    pass


class PaymentProviderUnavailable(BillingError):
    pass


class BillingService:
    def __init__(self, session: Session, provider: PaymentProvider) -> None:
        self.session = session
        self.provider = provider

    def upsert_customer(
        self,
        telegram_id: int,
        username: str | None,
        full_name: str | None,
        ref_code: str | None = None,
        *,
        mark_started: bool = True,
    ) -> Customer:
        customer = self.session.scalar(
            select(Customer).where(Customer.telegram_id == telegram_id)
        )
        if customer is None:
            customer = Customer(telegram_id=telegram_id)
            self.session.add(customer)
            self.session.flush()
        if mark_started and customer.first_started_at is None:
            self._attribute_by_ref_code(customer, ref_code)
            customer.first_started_at = now_utc()
        if username is not None:
            customer.username = username.strip().removeprefix("@") or None
        if full_name is not None:
            customer.full_name = full_name
        self.session.commit()
        return customer

    def _attribute_by_ref_code(self, customer: Customer, ref_code: str | None) -> bool:
        if customer.partner_id is not None or not ref_code:
            return False
        try:
            normalized = _normalize_ref_code(ref_code)
        except BillingError:
            return False
        partner = self.session.scalar(
            select(Partner).where(
                Partner.ref_code == normalized, Partner.is_active.is_(True)
            )
        )
        if partner is None or partner.telegram_id == customer.telegram_id:
            return False
        customer.partner_id = partner.id
        customer.referred_at = now_utc()
        return True

    def apply_partner_promo(self, telegram_id: int, promo_code: str) -> bool:
        customer = self.session.scalar(
            select(Customer)
            .where(Customer.telegram_id == telegram_id)
            .with_for_update()
        )
        if customer is None:
            raise BillingError("customer not found")
        if customer.partner_id is not None:
            return False
        partner = self.session.scalar(
            select(Partner).where(
                Partner.promo_code == _normalize_promo_code(promo_code),
                Partner.is_active.is_(True),
            )
        )
        if partner is None:
            raise BillingError("promo code not found")
        if partner.telegram_id == telegram_id:
            raise BillingError("self-referral is forbidden")
        customer.partner_id = partner.id
        customer.referred_at = now_utc()
        self.session.commit()
        return True

    def create_order(
        self, telegram_id: int, plan_code: str, idempotency_key: str
    ) -> tuple[Order, str | None]:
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
            return previous, self._checkout(previous)
        plan = self.session.get(Plan, plan_code)
        if plan is None or not plan.active:
            raise BillingError("plan not found")
        self._ensure_tier_can_be_purchased(customer, plan.access_tier)
        order = Order(
            customer_id=customer.id,
            idempotency_key=idempotency_key,
            plan_code=plan.code,
            access_tier=plan.access_tier,
            duration_days=plan.duration_days,
            amount_kopecks=plan.price_kopecks,
            provider=self.provider.name,
            provider_payment_id=None,
        )
        self.session.add(order)
        self.session.commit()
        return order, self._checkout(order)

    def _checkout(self, order: Order) -> str | None:
        if order.status != "pending":
            return None
        if order.provider != self.provider.name:
            raise BillingError("order belongs to another payment provider")
        try:
            if order.provider_payment_id is None or isinstance(
                self.provider, TestProvider
            ):
                payment = self.provider.create_payment(
                    order_id=order.id,
                    amount_kopecks=order.amount_kopecks,
                    currency=order.currency,
                    description=f"BALAGAN VPN: {order.duration_days} days",
                )
                self._validate_identity(order, payment)
                order.provider_payment_id = payment.payment_id
            else:
                payment = self.provider.get_payment(order.provider_payment_id)
                self._validate_identity(order, payment)
            order.last_error = None
            order.updated_at = now_utc()
            self.session.commit()
            return payment.checkout_url
        except PaymentProviderError as exc:
            self.session.rollback()
            stored = self.session.get(Order, order.id)
            if stored is not None:
                stored.last_error = str(exc)
                self.session.commit()
            raise PaymentProviderUnavailable("payment provider unavailable") from exc

    def reconcile_order(self, order_id: str) -> tuple[Order, str | None]:
        order = self.session.get(Order, order_id)
        if order is None:
            raise BillingError("order not found")
        if order.provider != self.provider.name:
            return order, None
        if order.status != "pending":
            return order, None
        checkout = self._checkout(order)
        if order.provider_payment_id is None:
            return order, checkout
        try:
            payment = self.provider.get_payment(order.provider_payment_id)
        except PaymentProviderError as exc:
            raise PaymentProviderUnavailable("payment provider unavailable") from exc
        self._apply_payment(order, payment)
        return order, checkout or payment.checkout_url

    def reconcile_provider_payment(self, payment_id: str) -> Order | None:
        order = self.session.scalar(
            select(Order).where(
                Order.provider == self.provider.name,
                Order.provider_payment_id == payment_id,
            )
        )
        if order is None:
            return None
        try:
            payment = self.provider.get_payment(payment_id)
        except PaymentProviderError as exc:
            raise PaymentProviderUnavailable("payment provider unavailable") from exc
        self._apply_payment(order, payment)
        return order

    def _apply_payment(self, order: Order, payment: PaymentSnapshot) -> None:
        self._validate_identity(order, payment)
        if payment.status == "succeeded" and payment.paid:
            self._mark_paid(
                order,
                provider_event_id=f"{payment.payment_id}:succeeded",
                event_type="payment.succeeded",
            )
            return
        if payment.status == "canceled":
            if order.status == "pending":
                order.status = "canceled"
                self._record_event(
                    order,
                    provider_event_id=f"{payment.payment_id}:canceled",
                    event_type="payment.canceled",
                )
                self.session.commit()
            return
        order.last_error = None
        order.updated_at = now_utc()
        self.session.commit()

    def _validate_identity(self, order: Order, payment: PaymentSnapshot) -> None:
        if order.provider_payment_id not in {None, payment.payment_id}:
            raise BillingError("provider payment id mismatch")
        if payment.order_id != order.id:
            raise BillingError("provider order id mismatch")
        if payment.amount_kopecks != order.amount_kopecks:
            raise BillingError("provider payment amount mismatch")
        if payment.currency != order.currency:
            raise BillingError("provider payment currency mismatch")
        if self.provider.name == "yookassa" and payment.test:
            raise BillingError("test YooKassa payment is forbidden")

    def confirm_test_payment(self, order_id: str, token: str) -> Order:
        if not isinstance(self.provider, TestProvider):
            raise BillingError("test payment provider is disabled")
        if not self.provider.verify(order_id, token):
            raise BillingError("invalid payment signature")
        order = self.session.get(Order, order_id)
        if order is None:
            raise BillingError("order not found")
        if order.status in {"paid", "provisioning", "retry_wait", "active"}:
            return order
        self._mark_paid(
            order,
            provider_event_id=f"test:{order.id}:succeeded",
            event_type="payment.succeeded",
        )
        return order

    def create_admin_grant_order(
        self, telegram_id: int, plan_code: str, idempotency_key: str
    ) -> Order:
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
            return previous
        plan = self.session.get(Plan, plan_code)
        if plan is None or not plan.active:
            raise BillingError("plan not found")
        self._ensure_tier_can_be_purchased(customer, plan.access_tier)
        order = Order(
            customer_id=customer.id,
            idempotency_key=idempotency_key,
            plan_code=plan.code,
            access_tier=plan.access_tier,
            duration_days=plan.duration_days,
            amount_kopecks=plan.price_kopecks,
            provider="admin",
            provider_payment_id=None,
        )
        self.session.add(order)
        self.session.flush()
        self._mark_paid(
            order,
            provider_event_id=f"admin:{order.id}:granted",
            event_type="admin.granted",
        )
        return order

    def _mark_paid(
        self,
        order: Order,
        *,
        provider_event_id: str,
        event_type: str,
    ) -> None:
        if order.status in {"paid", "provisioning", "retry_wait", "active"}:
            return
        customer = self.session.scalar(
            select(Customer).where(Customer.id == order.customer_id).with_for_update()
        )
        if customer is None:
            raise BillingError("customer not found")
        self._record_event(
            order,
            provider_event_id=provider_event_id,
            event_type=event_type,
        )
        if event_type == "payment.succeeded":
            self._create_partner_reward(customer, order)
        moment = now_utc()
        reserved = _aware(
            self.session.scalar(
                select(func.max(Order.target_expires_at)).where(
                    Order.customer_id == customer.id,
                    Order.id != order.id,
                    Order.status.in_(["paid", "provisioning", "retry_wait", "active"]),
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
            self.session.get(Order, order.id)

    def _create_partner_reward(self, customer: Customer, order: Order) -> None:
        if customer.partner_id is None:
            return
        partner = self.session.get(Partner, customer.partner_id)
        if partner is None or not partner.is_active:
            return
        if partner.commission_model == "first_payment":
            previous = self.session.scalar(
                select(PartnerTransaction.id).where(
                    PartnerTransaction.customer_id == customer.id,
                    PartnerTransaction.type == "reward",
                )
            )
            if previous is not None:
                return
        if partner.commission_model == "fixed":
            amount = partner.fixed_amount_kopecks or 0
        else:
            amount = order.amount_kopecks * partner.commission_basis_points // 10_000
        if amount <= 0:
            return
        self.session.add(
            PartnerTransaction(
                partner_id=partner.id,
                customer_id=customer.id,
                order_id=order.id,
                external_reference=order.provider_payment_id,
                amount_kopecks=amount,
                source_amount_kopecks=order.amount_kopecks,
                type="reward",
                comment=f"Комиссия за заказ {order.id}",
            )
        )

    def reconcile_refund(self, refund_id: str) -> Order | None:
        try:
            refund = self.provider.get_refund(refund_id)
        except PaymentProviderError as exc:
            raise PaymentProviderUnavailable("payment provider unavailable") from exc
        return self._apply_refund(refund)

    def _apply_refund(self, refund: RefundSnapshot) -> Order | None:
        if refund.status != "succeeded":
            return None
        order = self.session.scalar(
            select(Order).where(Order.provider_payment_id == refund.payment_id)
        )
        if order is None:
            return None
        if refund.currency != order.currency or refund.amount_kopecks <= 0:
            raise BillingError("provider refund mismatch")
        event_id = f"{refund.refund_id}:succeeded"
        if self.session.scalar(
            select(PaymentEvent.id).where(
                PaymentEvent.provider == order.provider,
                PaymentEvent.provider_event_id == event_id,
            )
        ):
            return order
        self._record_event(
            order,
            provider_event_id=event_id,
            event_type="refund.succeeded",
        )
        reward = self.session.scalar(
            select(PartnerTransaction)
            .where(
                PartnerTransaction.order_id == order.id,
                PartnerTransaction.type == "reward",
            )
            .with_for_update()
        )
        if reward is None:
            self.session.commit()
            return order
        existing = self.session.scalar(
            select(PartnerTransaction).where(
                PartnerTransaction.external_reference == refund.refund_id,
                PartnerTransaction.type == "refund",
            )
        )
        if existing is not None:
            self.session.commit()
            return order
        reversed_amount = abs(
            self.session.scalar(
                select(
                    func.coalesce(func.sum(PartnerTransaction.amount_kopecks), 0)
                ).where(
                    PartnerTransaction.order_id == order.id,
                    PartnerTransaction.type == "refund",
                )
            )
            or 0
        )
        previously_refunded = (
            self.session.scalar(
                select(
                    func.coalesce(func.sum(PartnerTransaction.source_amount_kopecks), 0)
                ).where(
                    PartnerTransaction.order_id == order.id,
                    PartnerTransaction.type == "refund",
                )
            )
            or 0
        )
        total_refunded = min(
            order.amount_kopecks, previously_refunded + refund.amount_kopecks
        )
        target_reversal = (
            reward.amount_kopecks * total_refunded // max(order.amount_kopecks, 1)
        )
        amount = min(
            target_reversal - reversed_amount,
            reward.amount_kopecks - reversed_amount,
        )
        if amount > 0:
            self.session.add(
                PartnerTransaction(
                    partner_id=reward.partner_id,
                    customer_id=reward.customer_id,
                    order_id=order.id,
                    external_reference=refund.refund_id,
                    amount_kopecks=-amount,
                    source_amount_kopecks=refund.amount_kopecks,
                    type="refund",
                    comment=f"Возврат по заказу {order.id}",
                )
            )
        self.session.commit()
        return order

    def create_partner(
        self,
        *,
        telegram_id: int | None,
        name: str,
        ref_code: str,
        promo_code: str | None,
        commission_basis_points: int,
        commission_model: str = "recurring_percent",
        fixed_amount_kopecks: int | None = None,
    ) -> Partner:
        if not 0 <= commission_basis_points <= 10_000:
            raise BillingError("commission must be between 0 and 100 percent")
        if commission_model not in {"recurring_percent", "first_payment", "fixed"}:
            raise BillingError("unsupported commission model")
        partner = Partner(
            telegram_id=telegram_id,
            name=name.strip(),
            ref_code=_normalize_ref_code(ref_code),
            promo_code=_normalize_promo_code(promo_code) if promo_code else None,
            commission_basis_points=commission_basis_points,
            commission_model=commission_model,
            fixed_amount_kopecks=fixed_amount_kopecks,
        )
        self.session.add(partner)
        try:
            self.session.commit()
        except IntegrityError as exc:
            self.session.rollback()
            raise BillingError(
                "partner ref, promo or telegram id already exists"
            ) from exc
        return partner

    def set_partner_active(self, ref_code: str, is_active: bool) -> Partner:
        partner = self._partner_by_ref(ref_code)
        partner.is_active = is_active
        self.session.commit()
        return partner

    def register_partner_payout(
        self, ref_code: str, amount_kopecks: int, reference: str, comment: str | None
    ) -> PartnerTransaction:
        previous = self.session.scalar(
            select(PartnerTransaction).where(
                PartnerTransaction.external_reference == reference,
                PartnerTransaction.type == "payout",
            )
        )
        if previous is not None:
            return previous
        partner = self.session.scalar(
            select(Partner)
            .where(Partner.ref_code == _normalize_ref_code(ref_code))
            .with_for_update()
        )
        if partner is None:
            raise BillingError("partner not found")
        stats = self.partner_stats(partner)
        if amount_kopecks <= 0 or amount_kopecks > stats["balance_kopecks"]:
            raise BillingError("payout exceeds available balance")
        item = PartnerTransaction(
            partner_id=partner.id,
            external_reference=reference,
            amount_kopecks=-amount_kopecks,
            type="payout",
            comment=comment,
        )
        self.session.add(item)
        try:
            self.session.commit()
        except IntegrityError as exc:
            self.session.rollback()
            raise BillingError("payout reference already exists") from exc
        return item

    def partner_for_telegram(self, telegram_id: int) -> Partner | None:
        return self.session.scalar(
            select(Partner).where(Partner.telegram_id == telegram_id)
        )

    def list_partners(self) -> list[Partner]:
        return list(self.session.scalars(select(Partner).order_by(Partner.created_at)))

    def _partner_by_ref(self, ref_code: str) -> Partner:
        partner = self.session.scalar(
            select(Partner).where(Partner.ref_code == _normalize_ref_code(ref_code))
        )
        if partner is None:
            raise BillingError("partner not found")
        return partner

    def partner_stats(self, partner: Partner) -> dict[str, int | str | None | bool]:
        paid_statuses = ["paid", "provisioning", "retry_wait", "active"]
        referred = select(Customer.id).where(Customer.partner_id == partner.id)
        paid_orders = select(Order).where(
            Order.customer_id.in_(referred),
            Order.provider != "admin",
            Order.status.in_(paid_statuses),
        )
        tx_amount = func.coalesce(func.sum(PartnerTransaction.amount_kopecks), 0)
        reward = (
            self.session.scalar(
                select(tx_amount).where(
                    PartnerTransaction.partner_id == partner.id,
                    PartnerTransaction.type == "reward",
                )
            )
            or 0
        )
        payout = abs(
            self.session.scalar(
                select(tx_amount).where(
                    PartnerTransaction.partner_id == partner.id,
                    PartnerTransaction.type == "payout",
                )
            )
            or 0
        )
        balance = (
            self.session.scalar(
                select(tx_amount).where(PartnerTransaction.partner_id == partner.id)
            )
            or 0
        )
        referred_users = (
            self.session.scalar(select(func.count()).select_from(referred.subquery()))
            or 0
        )
        paying_users = (
            self.session.scalar(
                select(func.count(func.distinct(Order.customer_id))).where(
                    Order.customer_id.in_(referred),
                    Order.provider != "admin",
                    Order.status.in_(paid_statuses),
                )
            )
            or 0
        )
        successful_payments = (
            self.session.scalar(
                select(func.count()).select_from(paid_orders.subquery())
            )
            or 0
        )
        revenue = (
            self.session.scalar(
                select(func.coalesce(func.sum(Order.amount_kopecks), 0)).where(
                    Order.customer_id.in_(referred),
                    Order.provider != "admin",
                    Order.status.in_(paid_statuses),
                )
            )
            or 0
        )
        return {
            "partner_id": partner.id,
            "telegram_id": partner.telegram_id,
            "name": partner.name,
            "ref_code": partner.ref_code,
            "promo_code": partner.promo_code,
            "commission_basis_points": partner.commission_basis_points,
            "is_active": partner.is_active,
            "referred_users": referred_users,
            "paying_users": paying_users,
            "successful_payments": successful_payments,
            "revenue_kopecks": revenue,
            "reward_kopecks": reward,
            "paid_out_kopecks": payout,
            "balance_kopecks": balance,
        }

    def _record_event(
        self,
        order: Order,
        *,
        provider_event_id: str,
        event_type: str,
    ) -> None:
        self.session.add(
            PaymentEvent(
                order_id=order.id,
                provider=order.provider,
                provider_event_id=provider_event_id,
                event_type=event_type,
            )
        )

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

    def _ensure_tier_can_be_purchased(
        self, customer: Customer, requested_tier: str
    ) -> None:
        expiry = _aware(customer.entitlement_expires_at)
        if (
            customer.entitlement_status == "active"
            and expiry is not None
            and expiry > now_utc()
            and customer.access_tier != requested_tier
        ):
            raise BillingError("access tier can only change after expiry")
        reserved_tier = self.session.scalar(
            select(Order.access_tier).where(
                Order.customer_id == customer.id,
                Order.status.in_(["pending", "paid", "provisioning", "retry_wait"]),
                Order.access_tier != requested_tier,
            )
        )
        if reserved_tier is not None:
            raise BillingError("another access tier order is already pending")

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
        conditions = [func.lower(Customer.username).in_([normalized, f"@{normalized}"])]
        try:
            telegram_id = int(normalized)
        except ValueError:
            pass
        else:
            conditions.append(Customer.telegram_id == telegram_id)
        return self.session.scalar(
            select(Customer)
            .where(or_(*conditions))
            .order_by(Customer.updated_at.desc())
            .limit(1)
        )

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
                select(AdminAction).order_by(AdminAction.created_at.desc()).limit(limit)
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


def process_one_job(session_factory: sessionmaker[Session], core: CoreClient) -> bool:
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
                    access_tier=order.access_tier,
                )
                customer.core_user_id = core_user.user_id
                customer.subscription_url = core_user.subscription_url
            else:
                core.set_entitlement(
                    user_id=customer.core_user_id,
                    order_id=order.id,
                    expires_at=target,
                    access_tier=order.access_tier,
                )
            if not customer.subscription_url or "<stable-token-redacted>" in (
                customer.subscription_url
            ):
                raise BillingError("customer subscription URL is unavailable")
            customer.entitlement_expires_at = target
            customer.entitlement_status = "active"
            customer.access_tier = order.access_tier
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


def process_one_pending_payment(
    session_factory: sessionmaker[Session],
    provider: PaymentProvider,
    *,
    poll_seconds: float,
) -> bool:
    if provider.name == "test":
        return False
    with session_factory() as session:
        cutoff = now_utc() - timedelta(seconds=poll_seconds)
        order = session.scalar(
            select(Order)
            .where(
                Order.provider == provider.name,
                Order.status == "pending",
                Order.provider_payment_id.is_not(None),
                Order.updated_at <= cutoff,
            )
            .order_by(Order.updated_at)
        )
        if order is None or order.provider_payment_id is None:
            return False
        try:
            BillingService(session, provider).reconcile_provider_payment(
                order.provider_payment_id
            )
        except BillingError as exc:
            session.rollback()
            stored = session.get(Order, order.id)
            if stored is not None:
                stored.last_error = str(exc)
                stored.updated_at = now_utc()
                session.commit()
        return True


def _aware(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    return value if value.tzinfo else value.replace(tzinfo=UTC)


def _normalize_ref_code(value: str) -> str:
    normalized = value.strip().lower()
    if not re.fullmatch(r"[a-z0-9][a-z0-9_-]{2,63}", normalized):
        raise BillingError("invalid referral code")
    return normalized


def _normalize_promo_code(value: str) -> str:
    normalized = value.strip().upper()
    if not re.fullmatch(r"[A-Z0-9][A-Z0-9_-]{2,63}", normalized):
        raise BillingError("invalid promo code")
    return normalized

from __future__ import annotations

import json
import re
from datetime import UTC, datetime, timedelta

from sqlalchemy import func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from .core_client import CoreClient
from .models import (
    Customer,
    DiscountPromo,
    Notification,
    Order,
    Partner,
    PaymentEvent,
    Plan,
    PromoRedemption,
    ProvisionJob,
    Subscription,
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


EXPIRY_REMINDER_HOURS = (24, 6, 1)


class BillingService:
    def __init__(
        self,
        session: Session,
        provider: PaymentProvider,
        core: CoreClient | None = None,
    ) -> None:
        self.session = session
        self.provider = provider
        self.core = core

    def visible_subscriptions(self, telegram_id: int) -> list[Subscription]:
        items = list(
            self.session.scalars(
                select(Subscription)
                .where(
                    Subscription.telegram_id == telegram_id,
                    Subscription.status != "deleted",
                )
                .order_by(Subscription.created_at.desc())
            )
        )
        visible = []
        changed = False
        for item in items:
            expired = item.status == "expired" or (
                item.expires_at is not None and _aware(item.expires_at) <= now_utc()
            )
            if (
                expired
                and item.core_subscription_id is not None
                and self.core is not None
            ):
                status = self.core.get_subscription_status(item.core_subscription_id)
                if status == "deleted":
                    item.status = "deleted"
                    changed = True
                    continue
                if status == "deleting":
                    continue
            visible.append(item)
        if changed:
            self.session.commit()
        return visible

    def _ensure_core_renewable(self, subscription: Subscription) -> None:
        if self.core is None:
            return
        if subscription.core_subscription_id is None:
            raise BillingError("Core subscription link is unavailable")
        status = self.core.get_subscription_status(subscription.core_subscription_id)
        if status not in {"active", "suspended"}:
            raise BillingError("subscription no longer exists in Core")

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

    def apply_promo_code(self, telegram_id: int, promo_code: str) -> dict:
        customer = self.session.scalar(
            select(Customer)
            .where(Customer.telegram_id == telegram_id)
            .with_for_update()
        )
        if customer is None:
            raise BillingError("customer not found")
        normalized = _normalize_promo_code(promo_code)
        partner = self.session.scalar(
            select(Partner).where(
                Partner.promo_code == normalized, Partner.is_active.is_(True)
            )
        )
        partner_status = "not_found"
        if partner is not None:
            if customer.partner_id is None and partner.telegram_id != telegram_id:
                customer.partner_id = partner.id
                customer.referred_at = now_utc()
                partner_status = "applied"
            else:
                partner_status = "already_attributed"

        discount = self.session.scalar(
            select(DiscountPromo).where(DiscountPromo.code == normalized)
        )
        discount_data = None
        if discount is not None:
            try:
                self._validate_discount_promo(discount, customer)
            except BillingError:
                if partner is None:
                    raise
            else:
                customer.selected_discount_promo_id = discount.id
                discount_data = {
                    "status": "selected",
                    "code": discount.code,
                    "discount_percent": discount.discount_percent,
                    "valid_until": discount.valid_until,
                }
        if partner is None and discount is None:
            raise BillingError("promo code not found")
        self.session.commit()
        return {"partner_status": partner_status, "discount": discount_data}

    def create_order(
        self,
        telegram_id: int,
        plan_code: str,
        idempotency_key: str,
        *,
        subscription_id: int | None = None,
    ) -> tuple[Order, str | None]:
        customer = self.session.scalar(
            select(Customer)
            .where(Customer.telegram_id == telegram_id)
            .with_for_update()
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
            if (
                previous.plan_code != plan_code
                or previous.operation
                != ("renew" if subscription_id is not None else "issue")
                or (
                    subscription_id is not None
                    and previous.subscription_id != subscription_id
                )
            ):
                raise BillingError("idempotency key belongs to a different order")
            if subscription_id is not None:
                subscription = self.session.get(Subscription, subscription_id)
                if subscription is None:
                    raise BillingError("subscription not found")
                self._ensure_core_renewable(subscription)
            return previous, self._checkout(previous)
        plan = self.session.scalar(select(Plan).where(Plan.code == plan_code))
        if plan is None or not plan.active:
            raise BillingError("plan not found")
        self._ensure_tier_can_be_purchased(customer, plan.access_tier)
        if subscription_id is not None:
            self._renewable_subscription(telegram_id, subscription_id, plan.access_tier)
        base_amount = plan.price_rubles
        amount = base_amount
        discount_amount = 0
        discount: DiscountPromo | None = None
        if customer.selected_discount_promo_id is not None:
            discount = self.session.scalar(
                select(DiscountPromo)
                .where(DiscountPromo.id == customer.selected_discount_promo_id)
                .with_for_update()
            )
            if discount is None:
                customer.selected_discount_promo_id = None
            else:
                try:
                    self._validate_discount_promo(discount, customer)
                except BillingError:
                    customer.selected_discount_promo_id = None
                    discount = None
                else:
                    discount_amount = _discount_amount(
                        base_amount, discount.discount_percent
                    )
                    amount = base_amount - discount_amount
        order = Order(
            customer_id=customer.id,
            operation="renew" if subscription_id is not None else "issue",
            subscription_id=subscription_id,
            idempotency_key=idempotency_key,
            plan_code=plan.code,
            access_tier=plan.access_tier,
            duration_days=plan.duration_days,
            amount_rubles=amount,
            base_amount_rubles=base_amount,
            discount_amount_rubles=discount_amount,
            discount_promo_id=discount.id if discount else None,
            provider=self.provider.name,
            provider_payment_id=None,
        )
        self.session.add(order)
        self.session.flush()
        if discount is not None:
            self.session.add(
                PromoRedemption(
                    promo_id=discount.id,
                    customer_id=customer.id,
                    order_id=order.id,
                    status="reserved",
                )
            )
            discount.redemption_count += 1
            customer.selected_discount_promo_id = None
        self.session.commit()
        return order, self._checkout(order)

    def _renewable_subscription(
        self, telegram_id: int, subscription_id: int, access_tier: str
    ) -> Subscription:
        subscription = self.session.scalar(
            select(Subscription)
            .where(
                Subscription.id == subscription_id,
                Subscription.telegram_id == telegram_id,
            )
            .with_for_update()
        )
        if subscription is None:
            raise BillingError("subscription not found")
        if subscription.status not in {"active", "expired"}:
            raise BillingError("subscription cannot be renewed")
        if (
            subscription.core_subscription_id is None
            or not subscription.subscription_url
        ):
            raise BillingError("subscription is not provisioned")
        self._ensure_core_renewable(subscription)
        plan = self.session.scalar(
            select(Plan).where(Plan.code == subscription.plan_code)
        )
        if plan is None or plan.access_tier != access_tier:
            raise BillingError("renewal cannot change access tier")
        return subscription

    def list_plan_prices(self, telegram_id: int | None = None) -> list[dict]:
        plans = list(
            self.session.scalars(
                select(Plan).where(Plan.active.is_(True)).order_by(Plan.sort_order)
            )
        )
        customer = None
        discount = None
        if telegram_id is not None:
            customer = self.session.scalar(
                select(Customer).where(Customer.telegram_id == telegram_id)
            )
        if customer is not None and customer.selected_discount_promo_id is not None:
            discount = self.session.get(
                DiscountPromo, customer.selected_discount_promo_id
            )
            if discount is not None:
                try:
                    self._validate_discount_promo(discount, customer)
                except BillingError:
                    discount = None
        result = []
        for plan in plans:
            item = {
                "code": plan.code,
                "display_name": plan.display_name,
                "access_tier": plan.access_tier,
                "duration_days": plan.duration_days,
                "price_rubles": plan.price_rubles,
                "discounted_price_rubles": None,
                "discount_percent": None,
            }
            if discount is not None:
                item["discounted_price_rubles"] = plan.price_rubles - _discount_amount(
                    plan.price_rubles, discount.discount_percent
                )
                item["discount_percent"] = discount.discount_percent
            result.append(item)
        return result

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
                    order_id=str(order.id),
                    amount_kopecks=order.amount_rubles * 100,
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

    def reconcile_order(self, order_id: int | str) -> tuple[Order, str | None]:
        order = self.session.get(Order, int(order_id))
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
                self._release_discount_reservation(order)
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
        if payment.order_id != str(order.id):
            raise BillingError("provider order id mismatch")
        if payment.amount_kopecks != order.amount_rubles * 100:
            raise BillingError("provider payment amount mismatch")
        if payment.currency != order.currency:
            raise BillingError("provider payment currency mismatch")
        if self.provider.name == "yookassa" and payment.test:
            raise BillingError("test YooKassa payment is forbidden")

    def confirm_test_payment(self, order_id: int | str, token: str) -> Order:
        if not isinstance(self.provider, TestProvider):
            raise BillingError("test payment provider is disabled")
        if not self.provider.verify(order_id, token):
            raise BillingError("invalid payment signature")
        order = self.session.get(Order, int(order_id))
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
        plan = self.session.scalar(select(Plan).where(Plan.code == plan_code))
        if plan is None or not plan.active:
            raise BillingError("plan not found")
        self._ensure_tier_can_be_purchased(customer, plan.access_tier)
        order = Order(
            customer_id=customer.id,
            idempotency_key=idempotency_key,
            plan_code=plan.code,
            access_tier=plan.access_tier,
            duration_days=plan.duration_days,
            amount_rubles=plan.price_rubles,
            base_amount_rubles=plan.price_rubles,
            discount_amount_rubles=0,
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

    def create_admin_renewal_order(
        self,
        telegram_id: int,
        subscription_id: int,
        plan_code: str,
        idempotency_key: str,
    ) -> Order:
        customer = self.session.scalar(
            select(Customer)
            .where(Customer.telegram_id == telegram_id)
            .with_for_update()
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
            subscription = self.session.get(Subscription, subscription_id)
            if subscription is None:
                raise BillingError("subscription not found")
            self._ensure_core_renewable(subscription)
            return previous
        subscription = self.session.scalar(
            select(Subscription)
            .where(
                Subscription.id == subscription_id,
                Subscription.telegram_id == telegram_id,
            )
            .with_for_update()
        )
        if subscription is None:
            raise BillingError("subscription not found")
        if subscription.status not in {"active", "expired"}:
            raise BillingError("subscription cannot be renewed")
        if (
            subscription.core_subscription_id is None
            or not subscription.subscription_url
        ):
            raise BillingError("subscription is not provisioned")
        self._ensure_core_renewable(subscription)
        plan = self.session.scalar(select(Plan).where(Plan.code == plan_code))
        if plan is None or not plan.active:
            raise BillingError("plan not found")
        current_plan = self.session.scalar(
            select(Plan).where(Plan.code == subscription.plan_code)
        )
        if current_plan is None or current_plan.access_tier != plan.access_tier:
            raise BillingError("renewal cannot change access tier")
        reserved_expiries = [
            _aware(value)
            for value in self.session.scalars(
                select(Order.target_expires_at).where(
                    Order.subscription_id == subscription.id,
                    Order.operation == "renew",
                    Order.status.in_(["paid", "provisioning", "retry_wait", "active"]),
                    Order.target_expires_at.is_not(None),
                )
            )
        ]
        base = max(
            [now_utc(), _aware(subscription.expires_at) or now_utc()]
            + [value for value in reserved_expiries if value is not None]
        )
        order = Order(
            customer_id=customer.id,
            subscription_id=subscription.id,
            idempotency_key=idempotency_key,
            operation="renew",
            plan_code=plan.code,
            access_tier=plan.access_tier,
            duration_days=plan.duration_days,
            amount_rubles=plan.price_rubles,
            base_amount_rubles=plan.price_rubles,
            discount_amount_rubles=0,
            provider="admin",
            provider_payment_id=None,
            target_expires_at=base + timedelta(days=plan.duration_days),
        )
        self.session.add(order)
        self.session.flush()
        self._mark_paid(
            order,
            provider_event_id=f"admin:{order.id}:renewed",
            event_type="admin.renewed",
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
        # Another payment notification may have committed while this one waited.
        self.session.refresh(order)
        if order.status in {"paid", "provisioning", "retry_wait", "active"}:
            return
        self._record_event(
            order,
            provider_event_id=provider_event_id,
            event_type=event_type,
        )
        moment = now_utc()
        if order.operation != "renew":
            order.target_expires_at = moment + timedelta(days=order.duration_days)
        elif order.target_expires_at is None:
            subscription = self._renewable_subscription(
                customer.telegram_id, order.subscription_id, order.access_tier
            )
            reserved = self.session.scalars(
                select(Order.target_expires_at).where(
                    Order.subscription_id == subscription.id,
                    Order.operation == "renew",
                    Order.status.in_(["paid", "provisioning", "retry_wait", "active"]),
                    Order.target_expires_at.is_not(None),
                )
            )
            base = max(
                [moment, _aware(subscription.expires_at) or moment]
                + [_aware(value) for value in reserved if value is not None]
            )
            order.target_expires_at = base + timedelta(days=order.duration_days)
        order.status = "paid"
        redemption = self.session.scalar(
            select(PromoRedemption).where(PromoRedemption.order_id == order.id)
        )
        if redemption is not None:
            redemption.status = "consumed"
        if order.operation != "renew":
            subscription = Subscription(
                telegram_id=customer.telegram_id,
                status="pending",
                plan_code=order.plan_code,
                issued_by="admin" if order.provider == "admin" else order.provider,
                expires_at=order.target_expires_at,
            )
            self.session.add(subscription)
            self.session.flush()
            order.subscription_id = subscription.id
        self.session.add(ProvisionJob(order_id=order.id))
        try:
            self.session.commit()
        except IntegrityError:
            self.session.rollback()
            self.session.get(Order, order.id)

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
        self.session.commit()
        return order

    def create_partner(
        self,
        *,
        telegram_id: int | None,
        name: str,
        ref_code: str,
        promo_code: str | None,
    ) -> Partner:
        partner = Partner(
            telegram_id=telegram_id,
            name=name.strip(),
            ref_code=_normalize_ref_code(ref_code),
            promo_code=_normalize_promo_code(promo_code) if promo_code else None,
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

    def create_discount_promo(
        self,
        *,
        actor_telegram_id: int,
        code: str,
        discount_percent: int,
        duration_hours: int,
        max_redemptions: int,
    ) -> DiscountPromo:
        normalized = _normalize_promo_code(code)
        promo = DiscountPromo(
            code=normalized,
            discount_percent=discount_percent,
            duration_hours=duration_hours,
            valid_until=_discount_valid_until(duration_hours),
            max_redemptions=max_redemptions,
            created_by_telegram_id=actor_telegram_id,
        )
        self.session.add(promo)
        try:
            self.session.commit()
        except IntegrityError as exc:
            self.session.rollback()
            raise BillingError("discount promo code already exists") from exc
        return promo

    def list_discount_promos(self) -> list[DiscountPromo]:
        return list(
            self.session.scalars(
                select(DiscountPromo).order_by(DiscountPromo.created_at.desc())
            )
        )

    def discount_promo(self, promo_id: int) -> DiscountPromo:
        promo = self.session.get(DiscountPromo, promo_id)
        if promo is None:
            raise BillingError("discount promo not found")
        return promo

    def update_discount_promo(
        self,
        promo_id: int,
        *,
        discount_percent: int | None = None,
        duration_hours: int | None = None,
        max_redemptions: int | None = None,
        is_active: bool | None = None,
    ) -> DiscountPromo:
        promo = self.session.scalar(
            select(DiscountPromo).where(DiscountPromo.id == promo_id).with_for_update()
        )
        if promo is None:
            raise BillingError("discount promo not found")
        if max_redemptions is not None and max_redemptions < promo.redemption_count:
            raise BillingError("limit cannot be lower than current usage")
        if discount_percent is not None:
            promo.discount_percent = discount_percent
        if duration_hours is not None:
            promo.duration_hours = duration_hours
            promo.valid_until = _discount_valid_until(duration_hours)
        if max_redemptions is not None:
            promo.max_redemptions = max_redemptions
        if is_active is not None:
            promo.is_active = is_active
        self.session.commit()
        return promo

    def _validate_discount_promo(
        self, promo: DiscountPromo, customer: Customer
    ) -> None:
        valid_until = _aware(promo.valid_until)
        if not promo.is_active or (
            valid_until is not None and valid_until <= now_utc()
        ):
            raise BillingError("discount promo is inactive or expired")
        if promo.redemption_count >= promo.max_redemptions:
            raise BillingError("discount promo limit reached")
        previous = self.session.scalar(
            select(PromoRedemption.id).where(
                PromoRedemption.promo_id == promo.id,
                PromoRedemption.customer_id == customer.id,
                PromoRedemption.status.in_(["reserved", "consumed"]),
            )
        )
        if previous is not None:
            raise BillingError("discount promo was already used")

    def _release_discount_reservation(self, order: Order) -> None:
        redemption = self.session.scalar(
            select(PromoRedemption)
            .where(
                PromoRedemption.order_id == order.id,
                PromoRedemption.status == "reserved",
            )
            .with_for_update()
        )
        if redemption is None:
            return
        promo = self.session.scalar(
            select(DiscountPromo)
            .where(DiscountPromo.id == redemption.promo_id)
            .with_for_update()
        )
        redemption.status = "released"
        if promo is not None:
            promo.redemption_count = max(0, promo.redemption_count - 1)

    def set_partner_active(self, ref_code: str, is_active: bool) -> Partner:
        partner = self._partner_by_ref(ref_code)
        partner.is_active = is_active
        self.session.commit()
        return partner

    def delete_partner(self, ref_code: str) -> str:
        partner = self.session.scalar(
            select(Partner)
            .where(Partner.ref_code == _normalize_ref_code(ref_code))
            .with_for_update()
        )
        if partner is None:
            raise BillingError("partner not found")
        referred_customer = self.session.scalar(
            select(Customer.id).where(Customer.partner_id == partner.id).limit(1)
        )
        if referred_customer is not None:
            raise BillingError("partner has referred users; disable it instead")
        deleted_ref_code = partner.ref_code
        self.session.delete(partner)
        try:
            self.session.commit()
        except IntegrityError as exc:
            self.session.rollback()
            raise BillingError(
                "partner has referred users; disable it instead"
            ) from exc
        return deleted_ref_code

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
        referred = select(Customer.id).where(Customer.partner_id == partner.id)
        referred_users = (
            self.session.scalar(select(func.count()).select_from(referred.subquery()))
            or 0
        )
        first_purchase_events = (
            select(
                Order.customer_id.label("customer_id"),
                func.min(PaymentEvent.id).label("event_id"),
            )
            .join(PaymentEvent, PaymentEvent.order_id == Order.id)
            .join(Customer, Customer.id == Order.customer_id)
            .where(
                Customer.partner_id == partner.id,
                Customer.referred_at.is_not(None),
                PaymentEvent.event_type == "payment.succeeded",
                PaymentEvent.created_at >= Customer.referred_at,
            )
            .group_by(Order.customer_id)
            .subquery()
        )
        first_purchase_total_rubles = (
            self.session.scalar(
                select(func.sum(Order.amount_rubles))
                .join(PaymentEvent, PaymentEvent.order_id == Order.id)
                .join(
                    first_purchase_events,
                    first_purchase_events.c.event_id == PaymentEvent.id,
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
            "is_active": partner.is_active,
            "referred_users": referred_users,
            "first_purchase_total_rubles": first_purchase_total_rubles,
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
        moment = now_utc()
        return list(
            self.session.scalars(
                select(Notification)
                .where(
                    Notification.status == "pending",
                    Notification.available_at <= moment,
                )
                .order_by(Notification.available_at, Notification.created_at)
                .limit(limit)
            )
        )

    def acknowledge_notification(self, notification_id: int | str) -> None:
        item = self.session.get(Notification, notification_id)
        if item is None:
            raise BillingError("notification not found")
        item.status = "sent"
        self.session.commit()

    def _ensure_tier_can_be_purchased(
        self, customer: Customer, requested_tier: str
    ) -> None:
        _ = customer, requested_tier

    def admin_stats(self) -> dict[str, int]:
        moment = now_utc()
        return {
            "customers": self.session.scalar(select(func.count(Customer.id))) or 0,
            "active_entitlements": self.session.scalar(
                select(func.count(Subscription.id)).where(
                    Subscription.status == "active",
                    Subscription.expires_at > moment,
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

    def suspend_customer(
        self, customer: Customer, core: CoreClient, *, actor_telegram_id: int
    ) -> Customer:
        subscriptions = list(
            self.session.scalars(
                select(Subscription).where(
                    Subscription.telegram_id == customer.telegram_id,
                    Subscription.status == "active",
                )
            )
        )
        core_subscription_ids = {
            item.core_subscription_id
            for item in subscriptions
            if item.core_subscription_id is not None
        }
        if not core_subscription_ids:
            core_user = core.get_user_by_telegram_id(customer.telegram_id)
            if core_user is None:
                raise BillingError("customer has no Core user")
            core_subscription_ids.add(core_user.subscription_id)
        for core_subscription_id in sorted(core_subscription_ids):
            core.suspend_user(subscription_id=core_subscription_id)
        self.session.query(Subscription).filter(
            Subscription.telegram_id == customer.telegram_id,
            Subscription.status == "active",
        ).update({Subscription.status: "suspended"})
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
        awaiting_replica = bool(
            job.last_error and job.last_error.startswith("awaiting_replica")
        )
        try:
            subscription = session.get(Subscription, order.subscription_id)
            if subscription is None:
                raise BillingError("subscription not found")
            target = _aware(order.target_expires_at)
            if target is None:
                raise BillingError("order expiry is unavailable")
            previous_expiry = _aware(subscription.expires_at)
            advances_expiry = previous_expiry is None or target > previous_expiry
            effective_target = (
                max(target, previous_expiry) if previous_expiry is not None else target
            )
            if awaiting_replica:
                # Resume publication checks without reissuing the entitlement.
                core_user = None
                subscription_url = subscription.subscription_url
            elif order.operation == "renew":
                if subscription.core_subscription_id is None:
                    raise BillingError("Core subscription link is unavailable")
                core_user = core.set_entitlement(
                    subscription_id=subscription.core_subscription_id,
                    order_id=order.id,
                    expires_at=effective_target,
                    access_tier=order.access_tier,
                )
                subscription_url = subscription.subscription_url
            else:
                core_user = core.create_user(
                    order_id=order.id,
                    telegram_id=customer.telegram_id,
                    expires_at=effective_target,
                    access_tier=order.access_tier,
                )
                subscription_url = core_user.subscription_url
            if not subscription_url or "<stable-token-redacted>" in subscription_url:
                raise BillingError("customer subscription URL is unavailable")
            if core_user is not None:
                subscription.core_subscription_id = core_user.subscription_id
            subscription.expires_at = effective_target
            subscription.subscription_url = subscription_url
            if advances_expiry:
                subscription.plan_code = order.plan_code
            job.last_error = "awaiting_replica"
            session.commit()
            awaiting_replica = True
            if not core.is_subscription_ready(subscription.core_subscription_id):
                job.available_at = now_utc() + timedelta(seconds=5)
                session.commit()
                return True
            subscription.issued_at = subscription.issued_at or now_utc()
            subscription.status = "active"
            order.status = "active"
            order.last_error = None
            job.status = "done"
            job.last_error = None
            payload = json.dumps(
                {
                    "order_id": order.id,
                    "plan_code": order.plan_code,
                    "expires_at": effective_target.isoformat(),
                    "subscription_url": subscription.subscription_url,
                },
                separators=(",", ":"),
            )
            notification = session.scalar(
                select(Notification).where(
                    Notification.subscription_id == subscription.id,
                    Notification.kind == "entitlement.active",
                )
            )
            if notification is None:
                notification = Notification(
                    subscription_id=subscription.id,
                    telegram_id=customer.telegram_id,
                    kind="entitlement.active",
                    payload=payload,
                )
                session.add(notification)
            else:
                notification.telegram_id = customer.telegram_id
                notification.payload = payload
                notification.status = "pending"
                notification.available_at = now_utc()
            session.commit()
        except Exception as exc:
            session.rollback()
            order = session.get(Order, job.order_id)
            job = session.get(ProvisionJob, job.order_id)
            if order is None or job is None:
                raise
            job.attempt_count += 1
            job.status = "retry_wait"
            job.last_error = (
                "awaiting_replica:" + type(exc).__name__
                if awaiting_replica
                else type(exc).__name__
            )
            job.available_at = now_utc() + timedelta(
                seconds=min(300, 2 ** min(job.attempt_count, 8))
            )
            order.status = "retry_wait"
            order.last_error = type(exc).__name__
            session.commit()
        return True


def schedule_expiry_reminders(
    session_factory: sessionmaker[Session], *, now: datetime | None = None
) -> int:
    moment = _aware(now) or now_utc()
    created = 0
    with session_factory() as session:
        subscriptions = list(
            session.scalars(
                select(Subscription).where(
                    Subscription.status == "active",
                    Subscription.expires_at.is_not(None),
                    Subscription.expires_at > moment,
                )
            )
        )
        for subscription in subscriptions:
            expiry = _aware(subscription.expires_at)
            if expiry is None:
                continue
            for hours_left in EXPIRY_REMINDER_HOURS:
                available_at = expiry - timedelta(hours=hours_left)
                if available_at <= moment:
                    continue
                kind = f"subscription.expiring.{hours_left}h"
                item = session.scalar(
                    select(Notification).where(
                        Notification.subscription_id == subscription.id,
                        Notification.kind == kind,
                    )
                )
                payload = json.dumps(
                    {
                        "subscription_id": subscription.id,
                        "plan_code": subscription.plan_code,
                        "expires_at": expiry.isoformat(),
                        "hours_left": hours_left,
                    },
                    separators=(",", ":"),
                )
                if item is None:
                    session.add(
                        Notification(
                            subscription_id=subscription.id,
                            telegram_id=subscription.telegram_id,
                            kind=kind,
                            payload=payload,
                            available_at=available_at,
                        )
                    )
                    created += 1
                elif item.status == "pending":
                    item.telegram_id = subscription.telegram_id
                    item.payload = payload
                    item.available_at = available_at
        session.commit()
    return created


def expire_subscriptions(
    session_factory: sessionmaker[Session], *, now: datetime | None = None
) -> int:
    moment = now or now_utc()
    with session_factory() as session:
        expired = (
            session.query(Subscription)
            .filter(
                Subscription.status == "active",
                Subscription.expires_at.is_not(None),
                Subscription.expires_at <= moment,
            )
            .update(
                {Subscription.status: "expired"},
                synchronize_session=False,
            )
        )
        session.commit()
        return expired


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


def _discount_amount(base_amount: int, discount_percent: int) -> int:
    return min(
        base_amount - 1,
        (base_amount * discount_percent + 50) // 100,
    )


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


def _discount_valid_until(duration_hours: int) -> datetime | None:
    return None if duration_hours == 0 else now_utc() + timedelta(hours=duration_hours)

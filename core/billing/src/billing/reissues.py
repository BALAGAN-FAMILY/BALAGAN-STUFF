"""Durable paid subscription reissues and administrator overage alerts."""

from __future__ import annotations

import json
from datetime import UTC, datetime, time, timedelta
from zoneinfo import ZoneInfo

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from .core_client import CoreClient
from .models import (
    Customer,
    Notification,
    Order,
    Subscription,
    SubscriptionReissue,
    now_utc,
)
from .service import BillingError

MOSCOW = ZoneInfo("Europe/Moscow")


def _aware(value: datetime) -> datetime:
    return value.replace(tzinfo=value.tzinfo or UTC)


def start_reissue(
    session: Session,
    *,
    subscription_id: int,
    telegram_id: int,
    actor_telegram_id: int,
) -> SubscriptionReissue:
    old = session.scalar(
        select(Subscription).where(Subscription.id == subscription_id).with_for_update()
    )
    if old is None or old.telegram_id != telegram_id:
        raise BillingError("subscription not found for customer")
    existing = session.get(SubscriptionReissue, subscription_id)
    if existing is not None and existing.status != "failed":
        return existing
    if (
        old.status != "active"
        or old.core_subscription_id is None
        or old.expires_at is None
        or _aware(old.expires_at) <= now_utc() + timedelta(minutes=5)
    ):
        raise BillingError("active subscription with five minutes remaining required")
    pending_renewal = session.scalar(
        select(Order.id).where(
            Order.subscription_id == subscription_id,
            Order.operation == "renew",
            Order.status.in_(["pending", "paid", "provisioning", "retry_wait"]),
        )
    )
    if pending_renewal is not None:
        raise BillingError("pending renewal must finish before reissue")
    job = existing or SubscriptionReissue(old_subscription_id=subscription_id)
    job.actor_telegram_id = actor_telegram_id
    job.status = "pending"
    job.replacement_core_subscription_id = None
    job.replacement_subscription_id = None
    job.replacement_url = None
    job.retire_at = None
    job.attempt_count = 0
    job.last_error = None
    job.available_at = now_utc()
    session.add(job)
    session.commit()
    return job


def reissue_status(session: Session, subscription_id: int) -> dict:
    job = session.get(SubscriptionReissue, subscription_id)
    if job is None:
        raise BillingError("reissue not found")
    return {
        "old_subscription_id": job.old_subscription_id,
        "replacement_subscription_id": job.replacement_subscription_id,
        "status": job.status,
        "retire_at": job.retire_at,
        "last_error": job.last_error,
    }


def process_one_reissue(
    session_factory: sessionmaker[Session], core: CoreClient
) -> bool:
    with session_factory() as session:
        job = session.scalar(
            select(SubscriptionReissue)
            .where(
                SubscriptionReissue.status.in_(
                    ["pending", "awaiting_replica", "retry_wait", "processing"]
                ),
                SubscriptionReissue.available_at <= now_utc(),
            )
            .order_by(
                SubscriptionReissue.available_at,
                SubscriptionReissue.old_subscription_id,
            )
            .limit(1)
        )
        if job is None:
            return False
        old = session.get(Subscription, job.old_subscription_id)
        if old is None or old.core_subscription_id is None:
            job.status = "failed"
            job.last_error = "old subscription missing"
            session.commit()
            return True
        job.status = "processing"
        job.available_at = now_utc() + timedelta(minutes=2)
        session.commit()
        try:
            if job.replacement_core_subscription_id is None:
                result = core.prepare_paid_reissue(old.core_subscription_id)
                expiry = datetime.fromisoformat(
                    result["expires_at"].replace("Z", "+00:00")
                )
                expected_tier = (
                    "regions" if old.plan_code.startswith("reg_") else "standard"
                )
                if (
                    _aware(expiry) != _aware(old.expires_at)
                    or result["device_limit"] != old.device_limit
                    or result["access_tier"] != expected_tier
                    or not result.get("replacement_url")
                ):
                    raise BillingError(
                        "Core replacement entitlement differs from Billing"
                    )
                job.replacement_core_subscription_id = result[
                    "replacement_subscription_id"
                ]
                job.replacement_url = result["replacement_url"]
                job.status = "awaiting_replica"
                session.commit()
            result = core.activate_paid_reissue(old.core_subscription_id)
            retire_at = datetime.fromisoformat(
                result["retire_at"].replace("Z", "+00:00")
            )
            if (
                result["replacement_subscription_id"]
                != job.replacement_core_subscription_id
            ):
                raise BillingError("Core replacement identity changed")
            if job.replacement_subscription_id is None:
                replacement = Subscription(
                    core_subscription_id=job.replacement_core_subscription_id,
                    telegram_id=old.telegram_id,
                    status="active",
                    plan_code=old.plan_code,
                    device_limit=old.device_limit,
                    legacy_pricing=old.legacy_pricing,
                    subscription_url=job.replacement_url,
                    issued_at=now_utc(),
                    expires_at=old.expires_at,
                    issued_by=old.issued_by,
                )
                session.add(replacement)
                session.flush()
                job.replacement_subscription_id = replacement.id
            else:
                replacement = session.get(Subscription, job.replacement_subscription_id)
                if replacement is None:
                    raise BillingError("replacement Billing subscription missing")
            old.status = "replaced"
            old.expires_at = retire_at
            for pending in session.scalars(
                select(Notification).where(
                    Notification.subscription_id == old.id,
                    Notification.status == "pending",
                )
            ):
                pending.status = "cancelled"
            job.retire_at = retire_at
            job.status = "done"
            job.last_error = None
            session.add(
                Notification(
                    subscription_id=replacement.id,
                    telegram_id=old.telegram_id,
                    kind="subscription.reissued",
                    dedup_key=f"reissue:{old.id}",
                    payload=json.dumps(
                        {
                            "old_subscription_id": old.id,
                            "new_subscription_id": replacement.id,
                            "plan_code": replacement.plan_code,
                            "subscription_url": replacement.subscription_url,
                            "retire_at": retire_at.isoformat(),
                        },
                        separators=(",", ":"),
                    ),
                )
            )
            session.commit()
        except httpx.HTTPStatusError as exc:
            session.rollback()
            job = session.get(SubscriptionReissue, job.old_subscription_id)
            try:
                detail = exc.response.json().get("detail")
            except ValueError:
                detail = None
            if exc.response.status_code == 409 and detail == "replacement not ready":
                if old.expires_at and _aware(old.expires_at) <= now_utc() + timedelta(
                    minutes=5
                ):
                    core.cancel_paid_reissue(old.core_subscription_id)
                    job.status = "failed"
                    job.last_error = "replacement not published before grace cutoff"
                else:
                    job.status = "awaiting_replica"
                    job.available_at = now_utc() + timedelta(seconds=5)
            elif exc.response.status_code == 409 and detail in {
                "not enough paid time remains for grace",
                "old subscription is no longer active",
                "only active paid subscriptions can be reissued",
                "at least five minutes must remain",
            }:
                core.cancel_paid_reissue(old.core_subscription_id)
                job.status = "failed"
                job.last_error = str(detail)
            else:
                job.status = "retry_wait"
                job.attempt_count += 1
                job.available_at = now_utc() + timedelta(
                    seconds=min(300, 2 ** min(job.attempt_count, 8))
                )
                job.last_error = f"Core HTTP {exc.response.status_code}"
            session.commit()
        except BillingError as exc:
            session.rollback()
            job = session.get(SubscriptionReissue, job.old_subscription_id)
            if "entitlement differs" in str(exc):
                core.cancel_paid_reissue(old.core_subscription_id)
                job.status = "failed"
                job.last_error = str(exc)
            else:
                job.status = "retry_wait"
                job.attempt_count += 1
                job.available_at = now_utc() + timedelta(
                    seconds=min(300, 2 ** min(job.attempt_count, 8))
                )
                job.last_error = type(exc).__name__
            session.commit()
        except (httpx.RequestError, ValueError, KeyError) as exc:
            session.rollback()
            job = session.get(SubscriptionReissue, job.old_subscription_id)
            job.status = "retry_wait"
            job.attempt_count += 1
            job.available_at = now_utc() + timedelta(
                seconds=min(300, 2 ** min(job.attempt_count, 8))
            )
            job.last_error = type(exc).__name__
            session.commit()
        return True


def enriched_overages(session: Session, core: CoreClient) -> list[dict]:
    rows = core.device_overages()
    customer_ids = {int(row["telegram_id"]) for row in rows if row.get("telegram_id")}
    customers = (
        {
            item.telegram_id: item
            for item in session.scalars(
                select(Customer).where(Customer.telegram_id.in_(customer_ids))
            )
        }
        if customer_ids
        else {}
    )
    for row in rows:
        customer = customers.get(row.get("telegram_id"))
        row["username"] = customer.username if customer else None
    return rows


def schedule_device_overage_alerts(
    session_factory: sessionmaker[Session],
    core: CoreClient,
    *,
    now: datetime | None = None,
) -> int:
    moment = _aware(now) if now else now_utc()
    violations = core.device_overages()
    active_ids = {int(row["subscription_id"]) for row in violations}
    created = 0
    with session_factory() as session:
        admins = list(
            session.scalars(select(Customer).where(Customer.is_admin.is_(True)))
        )
        customer_ids = {
            int(row["telegram_id"]) for row in violations if row.get("telegram_id")
        }
        customers = (
            {
                item.telegram_id: item
                for item in session.scalars(
                    select(Customer).where(Customer.telegram_id.in_(customer_ids))
                )
            }
            if customer_ids
            else {}
        )
        for row in violations:
            core_id = int(row["subscription_id"])
            exceeded = datetime.fromisoformat(
                row["device_limit_exceeded_at"].replace("Z", "+00:00")
            )
            first_day = _aware(exceeded).astimezone(MOSCOW).date()
            today = moment.astimezone(MOSCOW).date()
            customer = customers.get(row.get("telegram_id"))
            payload = json.dumps(
                {
                    "subscription_id": core_id,
                    "telegram_id": row.get("telegram_id"),
                    "username": customer.username if customer else None,
                    "device_count": row["device_count"],
                    "device_limit": row["device_limit"],
                    "kind": row["kind"],
                },
                separators=(",", ":"),
            )
            for admin in admins:
                keys = [(f"overage:{core_id}:{admin.telegram_id}:first", moment)]
                if today > first_day:
                    midnight = datetime.combine(
                        today, time.min, tzinfo=MOSCOW
                    ).astimezone(UTC)
                    keys.append(
                        (
                            f"overage:{core_id}:{admin.telegram_id}:{today:%Y%m%d}",
                            midnight,
                        )
                    )
                for key, available_at in keys:
                    if (
                        session.scalar(
                            select(Notification.id).where(Notification.dedup_key == key)
                        )
                        is None
                    ):
                        session.add(
                            Notification(
                                subscription_id=None,
                                telegram_id=admin.telegram_id,
                                kind="device.overage",
                                dedup_key=key,
                                payload=payload,
                                available_at=available_at,
                            )
                        )
                        created += 1
        for pending in session.scalars(
            select(Notification).where(
                Notification.kind == "device.overage", Notification.status == "pending"
            )
        ):
            try:
                core_id = int(json.loads(pending.payload)["subscription_id"])
            except (KeyError, ValueError, TypeError):
                continue
            if core_id not in active_ids:
                pending.status = "cancelled"
        session.commit()
    return created

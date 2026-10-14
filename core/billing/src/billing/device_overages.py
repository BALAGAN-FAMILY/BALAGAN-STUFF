"""Administrator notifications for historical device-limit overages."""

from __future__ import annotations

import json
from datetime import UTC, datetime, time
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from .core_client import CoreClient
from .models import Customer, Notification, now_utc

MOSCOW = ZoneInfo("Europe/Moscow")


def _aware(value: datetime) -> datetime:
    return value.replace(tzinfo=value.tzinfo or UTC)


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

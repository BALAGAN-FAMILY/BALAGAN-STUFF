from __future__ import annotations

from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session, sessionmaker

from .config import get_settings
from .core_client import CoreClient
from .database import create_session_factory
from .models import Customer, Order, Subscription


def repair_redacted_subscriptions(
    session_factory: sessionmaker[Session], core: CoreClient
) -> int:
    repaired = 0
    with session_factory() as session:
        subscriptions = session.scalars(
            select(Subscription).where(
                Subscription.subscription_url.contains("<stable-token-redacted>")
            )
        ).all()
        for subscription in subscriptions:
            order = session.scalar(
                select(Order)
                .where(Order.subscription_id == subscription.id)
                .order_by(Order.id.desc())
                .limit(1)
            )
            if order is None or order.target_expires_at is None:
                continue
            customer = session.get(Customer, order.customer_id)
            if customer is None:
                continue
            core_subscription = core.create_user(
                order_id=order.id,
                telegram_id=customer.telegram_id,
                expires_at=order.target_expires_at,
                access_tier=order.access_tier,
                device_limit=subscription.device_limit,
            )
            if "<stable-token-redacted>" in core_subscription.subscription_url:
                continue
            subscription.subscription_url = core_subscription.subscription_url
            subscription.core_subscription_id = core_subscription.subscription_id
            repaired += 1
        session.commit()
    return repaired


def main() -> None:
    settings = get_settings()
    engine = create_engine(settings.database_url)
    core = CoreClient(settings.core_url, settings.core_admin_key.get_secret_value())
    try:
        repaired = repair_redacted_subscriptions(
            create_session_factory(engine),
            core,
        )
        print(f"repaired={repaired}")
    finally:
        core.close()
        engine.dispose()


if __name__ == "__main__":
    main()

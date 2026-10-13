"""Confirm complete configuration and durable publication before notification."""

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from .config import Settings
from .models import Command, InboundInstance, Node, Subscription, UserAssignment
from .services import CoreService
from .subscription_replica import _digest, reconcile_subscriptions, render_subscription


def delivery_status(
    session: Session,
    service: CoreService,
    settings: Settings,
    subscription: Subscription,
) -> dict[str, str | bool]:
    assignments = session.scalars(
        select(UserAssignment)
        .where(
            UserAssignment.subscription_id == subscription.id,
            UserAssignment.subscription_generation == subscription.generation,
            UserAssignment.desired_status == "active",
        )
        .join(InboundInstance, UserAssignment.inbound_instance_id == InboundInstance.id)
        .join(Node, InboundInstance.node_id == Node.id)
        .where(Node.name.not_in(settings.subscription_optional_node_names))
        .where(or_(Node.pool.is_(None), Node.pool != "subscription-edge"))
    ).all()
    if not assignments or any(item.actual_status != "active" for item in assignments):
        return {"ready": False, "reason": "configs_pending"}
    if not settings.subscription_replica_node_name:
        return {"ready": False, "reason": "edge_not_configured"}
    reconcile_subscriptions(
        session, service, settings, subscription_ids={subscription.id}
    )
    snapshot = render_subscription(service, settings, subscription)
    node = session.scalar(
        select(Node).where(
            Node.name == settings.subscription_replica_node_name,
            Node.status == "active",
        )
    )
    if node is None or not snapshot.content.strip():
        return {"ready": False, "reason": "edge_pending"}
    latest = session.scalar(
        select(Command)
        .where(
            Command.node_id == node.id,
            Command.subscription_id == subscription.id,
            Command.command_type.in_(["subscription.upsert", "subscription.delete"]),
        )
        .order_by(Command.id.desc())
        .limit(1)
    )
    if latest is not None and latest.status == "succeeded":
        payload = latest.payload.get("payload", {})
        if (
            latest.command_type == "subscription.upsert"
            and payload.get("token_hash") == subscription.token.token_hash
            and isinstance(payload.get("content"), str)
            and isinstance(payload.get("headers"), dict)
            and _digest(payload["content"], payload["headers"], ignore_traffic=True)
            == snapshot.structural_digest
        ):
            return {"ready": True, "reason": "published"}
    return {"ready": False, "reason": "edge_pending"}

"""Read-only Core/edge digest parity without enrolling a new HWID."""

from __future__ import annotations

import json
import os
import urllib.request

from control_plane.config import Settings
from control_plane.crypto import ConfigCipher
from control_plane.database import create_database_engine, create_session_factory
from control_plane.models import Node, NodeReport, Subscription, SubscriptionToken
from control_plane.services import CoreService
from control_plane.subscription_replica import render_subscription
from sqlalchemy import select


def main() -> None:
    settings = Settings()
    if (
        not settings.subscription_replica_node_name
        or not settings.client_config_fernet_key
    ):
        raise RuntimeError("subscription replica node or cipher is not configured")
    engine = create_database_engine(settings.database_url)
    with create_session_factory(engine)() as session:
        token = session.scalar(
            select(SubscriptionToken)
            .join(Subscription)
            .where(
                Subscription.kind == "regular",
                Subscription.status == "active",
                Subscription.device_blocked_at.is_(None),
            )
            .order_by(SubscriptionToken.id.desc())
            .limit(1)
        )
        if token is None:
            raise RuntimeError("no active regular subscription for parity check")
        node = session.scalar(
            select(Node).where(Node.name == settings.subscription_replica_node_name)
        )
        if node is None:
            raise RuntimeError("subscription replica node not found")
        reports = session.scalars(
            select(NodeReport)
            .where(
                NodeReport.node_id == node.id,
                NodeReport.report_type.in_(["heartbeat", "capability_report"]),
            )
            .order_by(NodeReport.observed_at.desc())
        )
        manifest = next(
            (
                report.payload["subscription_replica_manifest"]
                for report in reports
                if isinstance(report.payload.get("subscription_replica_manifest"), dict)
            ),
            None,
        )
        if manifest is None:
            raise RuntimeError("subscription replica manifest unavailable")
        service = CoreService(
            session,
            public_url=settings.public_url,
            config_cipher=ConfigCipher(
                settings.client_config_fernet_key.get_secret_value()
            ),
        )
        snapshot = render_subscription(service, settings, token.subscription)
        equal = manifest.get(token.token_hash) == snapshot.digest
        print("existing subscription parity:", "digest_equal", equal)
        if not equal:
            raise SystemExit(1)
    if settings.family_api_key is None:
        raise RuntimeError("family API key is not configured")
    request = urllib.request.Request(
        "http://127.0.0.1:8080/api/v1/family/subscriptions",
        headers={
            "X-Family-Key": settings.family_api_key.get_secret_value(),
            "X-Family-Admin-Id": os.environ["BALAGAN_FAMILY_SMOKE_ADMIN_ID"],
        },
    )
    with urllib.request.urlopen(request, timeout=12) as response:  # noqa: S310
        family_items = json.loads(response.read())
        print("family API:", response.status, "items", len(family_items))


if __name__ == "__main__":
    main()

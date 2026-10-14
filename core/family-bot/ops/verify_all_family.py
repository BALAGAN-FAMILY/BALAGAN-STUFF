"""Read-only family parity verification without consuming HWID slots."""

from __future__ import annotations

import argparse
import json

from control_plane.config import Settings
from control_plane.crypto import ConfigCipher
from control_plane.database import create_database_engine, create_session_factory
from control_plane.models import Node, NodeReport, Subscription
from control_plane.services import CoreService
from control_plane.subscription_replica import render_subscription
from sqlalchemy import select

FORBIDDEN = (
    "subscription-userinfo",
    "download",
    "upload",
    "total",
    "expire",
    "support-url",
    "profile-web-page-url",
)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--owner", type=int, required=True)
    parser.add_argument("--verify-ownership", action="store_true")
    args = parser.parse_args()
    settings = Settings()
    if (
        not settings.client_config_fernet_key
        or not settings.subscription_replica_node_name
    ):
        raise RuntimeError("Core cipher and subscription replica node are required")
    engine = create_database_engine(settings.database_url)
    results = []
    with create_session_factory(engine)() as session:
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
        for row in session.scalars(
            select(Subscription)
            .where(Subscription.kind == "family")
            .order_by(Subscription.id)
        ):
            if args.verify_ownership and row.family_owner_telegram_id != args.owner:
                raise RuntimeError(f"unexpected owner for family {row.id}")
            if row.token is None:
                raise RuntimeError(f"missing token for family {row.id}")
            current = manifest.get(row.token.token_hash)
            active = (
                row.status not in {"deleting", "deleted"}
                and row.token.revoked_at is None
                and row.device_blocked_at is None
            )
            snapshot = render_subscription(service, settings, row) if active else None
            expected = snapshot.digest if snapshot else "deleted"
            valid = current == expected if active else current in {None, "deleted"}
            headers = snapshot.headers if snapshot else {}
            valid = valid and all(name not in headers for name in FORBIDDEN)
            results.append(
                {
                    "id": row.id,
                    "status": row.status,
                    "device_blocked": row.device_blocked_at is not None,
                    "digest_equal": current == expected,
                    "ok": valid,
                }
            )
    for result in results:
        print(json.dumps(result), flush=True)
    print(
        json.dumps(
            {"family_total": len(results), "passed": sum(r["ok"] for r in results)}
        )
    )
    if not all(row["ok"] for row in results):
        raise SystemExit(1)


if __name__ == "__main__":
    main()

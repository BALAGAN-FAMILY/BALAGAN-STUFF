"""Read-only Core/edge parity check without printing subscription tokens."""

from __future__ import annotations

import hashlib
import json
import os
import urllib.error
import urllib.request

from control_plane.config import Settings
from control_plane.crypto import ConfigCipher
from control_plane.database import create_database_engine, create_session_factory
from control_plane.models import Subscription, SubscriptionToken
from sqlalchemy import select

HEADERS = (
    "profile-title",
    "profile-update-interval",
    "subscription-userinfo",
    "support-url",
    "profile-web-page-url",
    "announce",
    "routing",
)


def fetch(url: str) -> tuple[int, str, dict[str, str | None]]:
    try:
        with urllib.request.urlopen(url, timeout=12) as response:  # noqa: S310
            body = response.read()
            headers = {name: response.headers.get(name) for name in HEADERS}
            return response.status, hashlib.sha256(body).hexdigest(), headers
    except urllib.error.HTTPError as exc:
        return exc.code, "", {}


def main() -> None:
    settings = Settings()
    if not settings.subscription_public_url or not settings.client_config_fernet_key:
        raise RuntimeError("subscription edge or cipher is not configured")
    engine = create_database_engine(settings.database_url)
    with create_session_factory(engine)() as session:
        token = session.scalar(
            select(SubscriptionToken)
            .join(Subscription)
            .where(
                Subscription.kind == "regular",
                Subscription.status == "active",
                SubscriptionToken.encrypted_token.is_not(None),
            )
            .order_by(SubscriptionToken.id.desc())
            .limit(1)
        )
        if token is None or token.encrypted_token is None:
            raise RuntimeError("no recoverable active token for read-only smoke")
        raw = ConfigCipher(
            settings.client_config_fernet_key.get_secret_value()
        ).decrypt(token.encrypted_token)
    core = fetch(f"http://127.0.0.1:8080/subscriptions/{raw}")
    edge = fetch(f"{settings.subscription_public_url.rstrip('/')}/subscription/{raw}")
    differing_headers = [
        name for name in HEADERS if core[2].get(name) != edge[2].get(name)
    ]
    print(
        "existing subscription parity:",
        "core_status",
        core[0],
        "edge_status",
        edge[0],
        "body_equal",
        core[1] == edge[1],
        "headers_equal",
        core[2] == edge[2],
        "differing_headers",
        differing_headers,
        "userinfo_present",
        (
            core[2].get("subscription-userinfo") is not None,
            edge[2].get("subscription-userinfo") is not None,
        ),
    )
    stable_differences = [
        name for name in differing_headers if name != "subscription-userinfo"
    ]
    if core[0] != 200 or edge[0] != 200 or core[1] != edge[1] or stable_differences:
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

"""Read-only verification of every existing family link; never prints credentials."""

from __future__ import annotations

import argparse
import hashlib
import json
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor

from control_plane.config import Settings
from control_plane.crypto import ConfigCipher
from control_plane.database import create_database_engine, create_session_factory
from control_plane.models import Subscription
from sqlalchemy import select

HEADERS = (
    "profile-title",
    "profile-update-interval",
    "subscription-userinfo",
    "download",
    "upload",
    "total",
    "expire",
    "support-url",
    "profile-web-page-url",
    "routing",
    "announce",
)
FORBIDDEN = (
    "subscription-userinfo",
    "download",
    "upload",
    "total",
    "expire",
    "support-url",
    "profile-web-page-url",
)


def fetch(url: str) -> tuple[int, str, dict]:
    try:
        with urllib.request.urlopen(url, timeout=15) as response:  # noqa: S310
            return (
                response.status,
                hashlib.sha256(response.read()).hexdigest(),
                {name: response.headers.get(name) for name in HEADERS},
            )
    except urllib.error.HTTPError as exc:
        return exc.code, "", {}
    except (urllib.error.URLError, TimeoutError):
        return 0, "", {}


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--owner", type=int, required=True)
    parser.add_argument("--verify-ownership", action="store_true")
    args = parser.parse_args()
    settings = Settings()
    if not settings.client_config_fernet_key or not settings.subscription_public_url:
        raise RuntimeError("cipher and public URL are required")
    cipher = ConfigCipher(settings.client_config_fernet_key.get_secret_value())
    engine = create_database_engine(settings.database_url)
    jobs = []
    with create_session_factory(engine)() as session:
        for row in session.scalars(
            select(Subscription)
            .where(Subscription.kind == "family")
            .order_by(Subscription.id)
        ):
            if args.verify_ownership and row.family_owner_telegram_id != args.owner:
                raise RuntimeError(f"unexpected owner for family {row.id}")
            if not row.token.encrypted_token:
                raise RuntimeError(f"missing encrypted token for family {row.id}")
            token = cipher.decrypt(row.token.encrypted_token)
            jobs.append((row.id, row.status, token))

    def verify(job: tuple[int, str, str]) -> dict:
        sub_id, status, token = job
        core = fetch(f"http://127.0.0.1:8080/subscription/{token}")
        edge = fetch(
            f"{settings.subscription_public_url.rstrip('/')}/subscription/{token}"
        )
        expected = 200 if status == "active" else 410
        valid = core[0] == edge[0] == expected
        if expected == 200:
            valid = valid and core[1:] == edge[1:]
            valid = valid and core[2].get("profile-title") == "VPN"
            valid = valid and core[2].get("profile-update-interval") == "1"
            valid = valid and all(core[2].get(name) is None for name in FORBIDDEN)
        return {
            "id": sub_id,
            "status": status,
            "core": core[0],
            "edge": edge[0],
            "ok": valid,
            "body_equal": core[1] == edge[1],
            "different_headers": [
                name for name in HEADERS if core[2].get(name) != edge[2].get(name)
            ],
            "profile_title": core[2].get("profile-title"),
            "update_interval": core[2].get("profile-update-interval"),
            "forbidden_headers": [
                name for name in FORBIDDEN if core[2].get(name) is not None
            ],
        }

    with ThreadPoolExecutor(max_workers=4) as executor:
        results = list(executor.map(verify, jobs))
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

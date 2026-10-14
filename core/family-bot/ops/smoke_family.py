"""Create, verify and revoke one temporary family subscription."""

from __future__ import annotations

import json
import os
import secrets
import time
import urllib.error
import urllib.request
from urllib.parse import urlsplit

from control_plane.config import Settings

BASE = "http://127.0.0.1:8080"
ABSENT = ("subscription-userinfo", "support-url", "profile-web-page-url")


def request(
    url: str,
    *,
    method: str = "GET",
    key: str | None = None,
    actor_id: int | None = None,
    hwid: str | None = None,
    data: bytes | None = None,
) -> tuple[int, bytes, dict[str, str]]:
    headers = {"X-Family-Key": key} if key else {}
    if actor_id is not None:
        headers["X-Family-Admin-Id"] = str(actor_id)
    if hwid is not None:
        headers["X-HWID"] = hwid
    if data is not None:
        headers["Content-Type"] = "application/json"
    item = urllib.request.Request(  # noqa: S310
        url, data=data, headers=headers, method=method
    )
    try:
        with urllib.request.urlopen(item, timeout=12) as response:  # noqa: S310
            return response.status, response.read(), dict(response.headers)
    except urllib.error.HTTPError as exc:
        return exc.code, b"", {}
    except urllib.error.URLError:
        return 0, b"", {}


def valid_family_response(result: tuple[int, bytes, dict[str, str]]) -> bool:
    code, body, headers = result
    lower = {name.lower(): value for name, value in headers.items()}
    return bool(
        code == 200
        and body
        and b"cdn-" in body
        and lower.get("profile-title") == "VPN"
        and lower.get("profile-update-interval") == "1"
        and all(name not in lower for name in ABSENT)
    )


def main() -> None:
    settings = Settings()
    if settings.family_api_key is None or not settings.subscription_public_url:
        raise RuntimeError("family API or edge URL is not configured")
    key = settings.family_api_key.get_secret_value()
    actor_id = int(os.environ["BALAGAN_FAMILY_SMOKE_ADMIN_ID"])
    if not 0 < actor_id <= 2**63 - 1:
        raise RuntimeError("smoke administrator ID must be a positive BIGINT")
    label = "deploy-check-" + secrets.token_hex(4)
    status, payload, _ = request(
        f"{BASE}/api/v1/family/subscriptions",
        method="POST",
        key=key,
        actor_id=actor_id,
        data=json.dumps({"label": label}).encode(),
    )
    if status != 201:
        raise RuntimeError(f"family create returned {status}")
    created = json.loads(payload)
    subscription_id = created["subscription_id"]
    token = urlsplit(created["subscription_url"]).path.rsplit("/", 1)[1]
    core_url = f"{BASE}/subscriptions/{token}"
    edge_url = f"{settings.subscription_public_url.rstrip('/')}/subscription/{token}"
    hwid = secrets.token_hex(16)
    ready = False
    revoked = False
    try:
        deadline = time.monotonic() + 180
        while time.monotonic() < deadline:
            core = request(core_url, hwid=hwid)
            edge = request(edge_url, hwid=hwid)
            if (
                valid_family_response(core)
                and valid_family_response(edge)
                and core[1] == edge[1]
            ):
                ready = True
                break
            time.sleep(4)
        print("family canary:", subscription_id, "core-edge-ready", ready)
    finally:
        revoke_status, _, _ = request(
            f"{BASE}/api/v1/family/subscriptions/{subscription_id}/revoke",
            method="POST",
            key=key,
            actor_id=actor_id,
        )
        if revoke_status == 200:
            deadline = time.monotonic() + 180
            while time.monotonic() < deadline:
                core_code, _, _ = request(core_url, hwid=hwid)
                edge_code, _, _ = request(edge_url, hwid=hwid)
                if core_code == edge_code == 410:
                    revoked = True
                    break
                time.sleep(4)
        print("family canary:", subscription_id, "revoked", revoked)
    if not ready or not revoked:
        raise SystemExit(1)


if __name__ == "__main__":
    main()

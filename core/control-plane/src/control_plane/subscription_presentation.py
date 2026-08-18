from __future__ import annotations

import base64
from dataclasses import dataclass
from datetime import UTC, datetime
from urllib.parse import quote


@dataclass(frozen=True, slots=True)
class SubscriptionEntry:
    content: str
    node_name: str
    instance_id: str
    profile: str


def render_happ_contents(
    entries: list[SubscriptionEntry],
    *,
    country_flag: str,
    country_name: str,
    whitelist_profiles: frozenset[str],
) -> list[str]:
    """Apply presentation-only labels without touching connection parameters."""

    rendered: list[str] = []
    regular_number = 0
    whitelist_number = 0
    whitelist_total = sum(
        entry.profile in whitelist_profiles for entry in entries
    )
    for entry in entries:
        if entry.profile in whitelist_profiles:
            whitelist_number += 1
            suffix = f"-{whitelist_number}" if whitelist_total > 1 else ""
            label = f"{country_flag} Белые списки{suffix}"
        else:
            regular_number += 1
            label = f"{country_flag} {country_name}-{regular_number}"
        rendered.append(_replace_uri_label(entry.content, label))
    return rendered


def happ_headers(
    *,
    status: str,
    expires_at: datetime | None,
    profile_title: str,
    update_interval_hours: int,
    support_url: str | None,
    web_page_url: str | None,
    announcement: str | None,
) -> dict[str, str]:
    headers = {
        "Cache-Control": "no-store",
        "X-Balagan-Subscription-Status": status,
        "profile-title": _encode_header_text(profile_title),
        "profile-update-interval": str(update_interval_hours),
    }
    if expires_at is not None:
        aware_expiry = (
            expires_at.replace(tzinfo=UTC)
            if expires_at.tzinfo is None
            else expires_at.astimezone(UTC)
        )
        headers["subscription-userinfo"] = (
            f"upload=0; download=0; total=0; expire={int(aware_expiry.timestamp())}"
        )
    if support_url:
        headers["support-url"] = support_url
    if web_page_url:
        headers["profile-web-page-url"] = web_page_url
    if announcement:
        encoded = base64.b64encode(announcement.encode("utf-8")).decode("ascii")
        headers["announce"] = f"base64:{encoded}"
    return headers


def _replace_uri_label(content: str, label: str) -> str:
    if not content.startswith("vless://"):
        return content
    base, _, _old_fragment = content.partition("#")
    return f"{base}#{quote(label, safe='')}"


def _encode_header_text(value: str) -> str:
    try:
        value.encode("ascii")
    except UnicodeEncodeError:
        encoded = base64.b64encode(value.encode("utf-8")).decode("ascii")
        return f"base64:{encoded}"
    return value

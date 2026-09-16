from __future__ import annotations

import base64
import json
from collections import Counter, defaultdict
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from urllib.parse import quote


@dataclass(frozen=True, slots=True)
class SubscriptionEntry:
    content: str
    node_name: str
    instance_id: str
    profile: str
    name: str | None = None


DIRECT_RU_GEOSITES = (
    "geosite:category-bank-ru",
    "geosite:category-gov-ru",
    "geosite:vk",
    "geosite:yandex",
    "geosite:ozon",
    "geosite:wildberries",
    "domain:twinby.com",
)

PRIVATE_NETWORKS = (
    "10.0.0.0/8",
    "172.16.0.0/12",
    "192.168.0.0/16",
    "169.254.0.0/16",
    "224.0.0.0/4",
    "255.255.255.255",
)

PROFILE_LABELS = {
    "vless-tcp": "Reality",
    "xhttp-direct": "XHTTP",
    "grpc": "gRPC",
    "hysteria2": "Hysteria2",
    "trojan-grpc": "Trojan gRPC",
}


def render_happ_contents(
    entries: list[SubscriptionEntry],
    *,
    country_flag: str,
    country_name: str,
    whitelist_profiles: frozenset[str],
    node_countries: Mapping[str, Mapping[str, str]] | None = None,
) -> list[str]:
    """Apply presentation-only labels without touching connection parameters."""

    rendered: list[str] = []
    countries = node_countries or {}
    regular_numbers: defaultdict[str, int] = defaultdict(int)
    whitelist_numbers: defaultdict[str, int] = defaultdict(int)
    whitelist_totals = Counter(
        entry.node_name
        for entry in entries
        if entry.profile in whitelist_profiles
    )
    for entry in entries:
        if entry.name:
            rendered.append(_replace_uri_label(entry.content, entry.name))
            continue
        node_country = countries.get(entry.node_name, {})
        entry_flag = node_country.get("flag") or country_flag
        entry_country = node_country.get("name") or country_name
        if entry.profile in whitelist_profiles:
            whitelist_numbers[entry.node_name] += 1
            suffix = (
                f"-{whitelist_numbers[entry.node_name]}"
                if whitelist_totals[entry.node_name] > 1
                else ""
            )
            label = f"{entry_flag} Белые списки{suffix}"
        else:
            regular_numbers[entry.node_name] += 1
            label = (
                f"{entry_flag} {entry_country}-"
                f"{regular_numbers[entry.node_name]}"
            )
            if transport := PROFILE_LABELS.get(entry.profile):
                label = f"{label} · {transport}"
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
    routing_link: str | None = None,
    upload_bytes: int = 0,
    download_bytes: int = 0,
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
            f"upload={upload_bytes}; download={download_bytes}; total=0; "
            f"expire={int(aware_expiry.timestamp())}"
        )
    if support_url:
        headers["support-url"] = support_url
    if web_page_url:
        headers["profile-web-page-url"] = web_page_url
    if announcement:
        encoded = base64.b64encode(announcement.encode("utf-8")).decode("ascii")
        headers["announce"] = f"base64:{encoded}"
    if routing_link:
        headers["routing"] = routing_link
    return headers


def build_happ_routing_link(
    *,
    profile_name: str,
    geoip_url: str,
    geosite_url: str,
) -> str:
    """Build an auto-activating Happ profile with a narrow RU direct scope."""

    profile = {
        "Name": profile_name,
        "GlobalProxy": "true",
        "RemoteDNSType": "DoH",
        "RemoteDNSDomain": "https://cloudflare-dns.com/dns-query",
        "RemoteDNSIP": "1.1.1.1",
        "DomesticDNSType": "DoH",
        "DomesticDNSDomain": "https://common.dot.dns.yandex.net/dns-query",
        "DomesticDNSIP": "77.88.8.8",
        "Geoipurl": geoip_url,
        "Geositeurl": geosite_url,
        "DnsHosts": {
            "cloudflare-dns.com": "1.1.1.1",
            "common.dot.dns.yandex.net": "77.88.8.8",
        },
        "DirectSites": list(DIRECT_RU_GEOSITES),
        "DirectIp": list(PRIVATE_NETWORKS),
        "ProxySites": [],
        "ProxyIp": [],
        "BlockSites": [],
        "BlockIp": [],
        "DomainStrategy": "IPIfNonMatch",
        "FakeDNS": "false",
    }
    payload = json.dumps(
        profile, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    )
    encoded = base64.b64encode(payload.encode("utf-8")).decode("ascii")
    return f"happ://routing/onadd/{encoded}"


def _replace_uri_label(content: str, label: str) -> str:
    if not content.startswith(("vless://", "trojan://", "hysteria2://")):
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

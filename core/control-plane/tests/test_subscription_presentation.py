from __future__ import annotations

import base64
import hashlib
import json
from datetime import UTC, datetime, timedelta
from urllib.parse import unquote

from fastapi.testclient import TestClient
from sqlalchemy import select

from control_plane.app import create_app
from control_plane.models import Command, InboundInstance
from control_plane.subscription_presentation import (
    SubscriptionEntry,
    build_happ_routing_link,
    happ_headers,
    render_happ_contents,
)

from .helpers import seeded_service


def test_happ_labels_are_stable_and_connection_parameters_are_unchanged() -> None:
    entries = [
        SubscriptionEntry(
            content="vless://uuid@node.example:9443?type=grpc#technical-grpc",
            node_name="canary-ru-01",
            instance_id="canary-grpc",
            profile="grpc",
        ),
        SubscriptionEntry(
            content="vless://uuid@cdn.example:443?type=xhttp#dura",
            node_name="canary-ru-01",
            instance_id="canary-xhttp-cdn",
            profile="xhttp-cdn",
        ),
        SubscriptionEntry(
            content="vless://uuid@node.example:10443?type=tcp#technical-tcp",
            node_name="canary-ru-01",
            instance_id="canary-vless-tcp",
            profile="vless-tcp",
        ),
    ]

    rendered = render_happ_contents(
        entries,
        country_flag="🇳🇱",
        country_name="Нидерланды",
        whitelist_profiles=frozenset({"xhttp-cdn"}),
    )

    assert [unquote(item.rpartition("#")[2]) for item in rendered] == [
        "🇳🇱 Нидерланды-1 · gRPC",
        "🇳🇱 Белые списки",
        "🇳🇱 Нидерланды-2 · Reality",
    ]
    assert [item.partition("#")[0] for item in rendered] == [
        item.partition("#")[0] for item in (entry.content for entry in entries)
    ]


def test_happ_labels_support_hysteria2_and_trojan() -> None:
    entries = [
        SubscriptionEntry(
            content="hysteria2://secret@node.example:5443?obfs=salamander#old",
            node_name="node",
            instance_id="hysteria",
            profile="hysteria2",
        ),
        SubscriptionEntry(
            content="trojan://secret@node.example:6443?type=grpc#old",
            node_name="node",
            instance_id="trojan",
            profile="trojan-grpc",
        ),
    ]
    rendered = render_happ_contents(
        entries,
        country_flag="🇷🇺",
        country_name="Россия",
        whitelist_profiles=frozenset(),
    )
    assert [unquote(item.rpartition("#")[2]) for item in rendered] == [
        "🇷🇺 Россия-1 · Hysteria2",
        "🇷🇺 Россия-2 · Trojan gRPC",
    ]


def test_happ_labels_use_country_and_numbering_per_node() -> None:
    entries = [
        SubscriptionEntry(
            content="vless://uuid@nl.example:9443?type=grpc#old",
            node_name="neth1",
            instance_id="neth1-grpc",
            profile="grpc",
        ),
        SubscriptionEntry(
            content="vless://uuid@fr.example:9443?type=grpc#old",
            node_name="fra1",
            instance_id="fra1-grpc",
            profile="grpc",
        ),
        SubscriptionEntry(
            content="vless://uuid@fr.example:443?type=xhttp#old",
            node_name="fra1",
            instance_id="fra1-xhttp-cdn",
            profile="xhttp-cdn",
        ),
    ]

    rendered = render_happ_contents(
        entries,
        country_flag="🇳🇱",
        country_name="Нидерланды",
        whitelist_profiles=frozenset({"xhttp-cdn"}),
        node_countries={"fra1": {"flag": "🇫🇷", "name": "Франция"}},
    )

    assert [unquote(item.rpartition("#")[2]) for item in rendered] == [
        "🇳🇱 Нидерланды-1 · gRPC",
        "🇫🇷 Франция-1 · gRPC",
        "🇫🇷 Белые списки",
    ]


def test_happ_headers_include_card_metadata_and_exact_expiry() -> None:
    expiry = datetime(2026, 9, 5, 12, 0, tzinfo=UTC)
    headers = happ_headers(
        status="active",
        expires_at=expiry,
        profile_title="BALAGAN VPN",
        update_interval_hours=1,
        support_url="https://t.me/balagan_vpn_bot",
        web_page_url="https://t.me/balagan_vpn_bot",
        announcement="⚡ Управление подпиской: @balagan_vpn_bot",
    )

    assert headers["profile-title"] == "BALAGAN VPN"
    assert headers["profile-update-interval"] == "1"
    assert headers["support-url"] == "https://t.me/balagan_vpn_bot"
    assert headers["profile-web-page-url"] == "https://t.me/balagan_vpn_bot"
    assert headers["subscription-userinfo"] == (
        f"upload=0; download=0; total=0; expire={int(expiry.timestamp())}"
    )
    assert base64.b64decode(headers["announce"].removeprefix("base64:")).decode() == (
        "⚡ Управление подпиской: @balagan_vpn_bot"
    )


def test_non_ascii_profile_title_is_safe_for_http_headers() -> None:
    headers = happ_headers(
        status="active",
        expires_at=None,
        profile_title="БАЛАГАН",
        update_interval_hours=1,
        support_url=None,
        web_page_url=None,
        announcement=None,
    )

    encoded = headers["profile-title"].removeprefix("base64:")
    assert base64.b64decode(encoded).decode("utf-8") == "БАЛАГАН"


def test_happ_headers_include_actual_unlimited_traffic_counters() -> None:
    expiry = datetime(2026, 9, 1, tzinfo=UTC)
    headers = happ_headers(
        status="active",
        expires_at=expiry,
        profile_title="BALAGAN VPN",
        update_interval_hours=1,
        support_url=None,
        web_page_url=None,
        announcement=None,
        upload_bytes=123,
        download_bytes=456,
    )

    assert headers["subscription-userinfo"] == (
        f"upload=123; download=456; total=0; expire={int(expiry.timestamp())}"
    )


def test_happ_routing_profile_directs_only_requested_ru_categories() -> None:
    link = build_happ_routing_link(
        profile_name="BALAGAN · РФ напрямую",
        geoip_url="https://assets.example/geoip.dat",
        geosite_url="https://assets.example/geosite.dat",
    )

    prefix = "happ://routing/onadd/"
    assert link.startswith(prefix)
    profile = json.loads(base64.b64decode(link.removeprefix(prefix)))
    assert profile["Name"] == "BALAGAN · РФ напрямую"
    assert profile["GlobalProxy"] == "true"
    assert profile["DirectSites"] == [
        "geosite:category-bank-ru",
        "geosite:category-gov-ru",
        "geosite:vk",
        "geosite:yandex",
        "geosite:ozon",
        "geosite:wildberries",
        "domain:twinby.com",
    ]
    assert "geoip:ru" not in profile["DirectIp"]
    assert "geosite:category-ru" not in profile["DirectSites"]
    assert profile["ProxySites"] == []
    assert profile["RemoteDNSDomain"] == (
        "https://cloudflare-dns.com/dns-query"
    )
    assert profile["DomesticDNSDomain"] == (
        "https://common.dot.dns.yandex.net/dns-query"
    )
    assert len(link) < 4_096


def test_subscription_endpoint_returns_happ_card_and_friendly_names(
    session_factory, settings, engine
) -> None:
    service, node_id, session = seeded_service(
        session_factory, "nl-grpc", "nl-xhttp-cdn", "nl-vless-tcp"
    )
    expiry = datetime.now(UTC) + timedelta(days=30)
    user, raw_token = service.create_user(expires_at=expiry)
    cdn_inbound = session.scalar(
        select(InboundInstance).where(InboundInstance.instance_id == "nl-xhttp-cdn")
    )
    assert cdn_inbound is not None
    cdn_inbound.profile = "xhttp-cdn"
    grpc_inbound = session.scalar(
        select(InboundInstance).where(InboundInstance.instance_id == "nl-grpc")
    )
    assert grpc_inbound is not None
    grpc_inbound.profile = "grpc"
    tcp_inbound = session.scalar(
        select(InboundInstance).where(
            InboundInstance.instance_id == "nl-vless-tcp"
        )
    )
    assert tcp_inbound is not None
    tcp_inbound.profile = "vless-tcp"
    session.commit()
    command = session.scalar(select(Command).where(Command.user_id == user.id))
    assert command is not None
    uris = {
        "nl-grpc": "vless://uuid@node.example:9443?type=grpc#nl-grpc",
        "nl-xhttp-cdn": "vless://uuid@cdn.example:443?type=xhttp#dura",
        "nl-vless-tcp": "vless://uuid@node.example:10443?type=tcp#nl-vless-tcp",
    }
    configs = []
    effects = []
    for instance_id, uri in uris.items():
        effects.append({"inbound_instance_id": instance_id, "status": "applied"})
        configs.append(
            {
                "inbound_instance_id": instance_id,
                "config_type": "uri",
                "media_type": "text/uri-list",
                "content": uri,
                "content_hash": f"sha256:{hashlib.sha256(uri.encode()).hexdigest()}",
            }
        )
    service.apply_command_result(
        node_id,
        {
            "command_id": command.id,
            "status": "succeeded",
            "desired_revision": command.desired_revision,
            "applied_revision": command.desired_revision,
            "started_at": "2026-08-19T00:00:00Z",
            "finished_at": "2026-08-19T00:00:01Z",
            "effects": effects,
            "client_configs": configs,
            "error": None,
        },
    )

    app = create_app(settings, engine=engine)
    with TestClient(app) as client:
        response = client.get(f"/subscriptions/{raw_token}", headers={"X-HWID": "test-device"})

    assert response.status_code == 200
    assert response.headers["profile-title"] == "BALAGAN VPN"
    assert response.headers["profile-update-interval"] == "1"
    assert response.headers["support-url"] == "https://t.me/balagan_vpn_bot"
    routing_link = response.headers["routing"]
    routing_profile = json.loads(
        base64.b64decode(routing_link.removeprefix("happ://routing/onadd/"))
    )
    assert routing_profile["DirectSites"] == [
        "geosite:category-bank-ru",
        "geosite:category-gov-ru",
        "geosite:vk",
        "geosite:yandex",
        "geosite:ozon",
        "geosite:wildberries",
        "domain:twinby.com",
    ]
    assert f"expire={int(expiry.timestamp())}" in response.headers[
        "subscription-userinfo"
    ]
    labels = [
        unquote(line.rpartition("#")[2])
        for line in response.text.splitlines()
        if line
    ]
    assert labels == [
        "🇳🇱 Нидерланды-1 · gRPC",
        "🇳🇱 Белые списки",
        "🇳🇱 Нидерланды-2 · Reality",
    ]

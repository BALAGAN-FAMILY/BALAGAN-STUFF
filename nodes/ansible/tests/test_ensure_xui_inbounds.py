from __future__ import annotations

import importlib.util
from pathlib import Path
from typing import Any

import pytest

MODULE_PATH = (
    Path(__file__).resolve().parents[1]
    / "roles/xui_inbounds/files/ensure_xui_inbounds.py"
)
SPEC = importlib.util.spec_from_file_location("ensure_xui_inbounds", MODULE_PATH)
assert SPEC is not None and SPEC.loader is not None
MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)


class FakeApi:
    def __init__(self, inbounds: list[dict[str, Any]] | None = None) -> None:
        self.inbounds = inbounds or []
        self.updates = 0
        self.adds = 0

    def list_inbounds(self) -> list[dict[str, Any]]:
        return self.inbounds

    def add(self, payload: dict[str, Any]) -> None:
        self.adds += 1
        self.inbounds.append({"id": 100 + self.adds, **payload})

    def update(self, inbound_id: int, payload: dict[str, Any]) -> None:
        self.updates += 1
        index = next(i for i, item in enumerate(self.inbounds) if item["id"] == inbound_id)
        self.inbounds[index] = {"id": inbound_id, **payload}


def _xhttp_instance(port: int) -> dict[str, Any]:
    return {
        "enabled": True,
        "instance_id": "node-xhttp-direct",
        "profile": "xhttp-direct",
        "api_port": 9101,
        "inbound_template": "inbound-xhttp.yml.j2",
        "inbound": {
            "id": 0,
            "protocol": "vless",
            "listen": {"host": "0.0.0.0", "port": port},
            "public": {"host": "node.example", "port": port},
            "network": "xhttp",
            "security": "reality",
            "xhttp": {"path": "/connect", "host": "node.example", "mode": "auto"},
            "reality": {
                "sni": "target.example",
                "fingerprint": "chrome",
                "private_key": "private-key",
                "public_key": "public-key",
                "short_id": "0123456789abcdef",
            },
        },
    }


def _run(api: FakeApi, desired: dict[str, Any], state: dict[str, Any] | None = None):
    return MODULE.ensure(
        api,
        desired,
        state or {},
        xray_binary="/unused/xray",
        tls_certificate="/cert.pem",
        tls_private_key="/key.pem",
    )


def test_parse_x25519_supports_current_xray_labels() -> None:
    private_key, public_key = MODULE.parse_x25519_output(
        "PrivateKey: private-value\nPassword: public-value\nHash32: ignored\n"
    )
    assert private_key == "private-value"
    assert public_key == "public-value"


def test_parse_x25519_public_key_supports_derived_key_output() -> None:
    assert MODULE.parse_x25519_public_key("Password: public-value\n") == "public-value"
    assert (
        MODULE.parse_x25519_public_key("Password (PublicKey): public-value\n")
        == "public-value"
    )


def test_create_is_idempotent_and_private_key_is_not_returned() -> None:
    api = FakeApi()
    desired = {"instances": [_xhttp_instance(8443)]}
    changed, resolved, state = _run(api, desired)
    assert changed is True
    assert api.adds == 1
    assert resolved[0]["inbound"]["id"] == 101
    assert "private_key" not in resolved[0]["inbound"]["reality"]
    assert state["instances"]["node-xhttp-direct"]["private_key"] == "private-key"
    stream = MODULE._as_object(api.inbounds[0]["streamSettings"])
    assert stream["realitySettings"]["target"] == "target.example:443"
    assert "dest" not in stream["realitySettings"]
    metadata = stream["realitySettings"]["settings"]
    assert metadata == {
        "publicKey": "public-key",
        "fingerprint": "chrome",
        "serverName": "target.example",
        "spiderX": "/",
    }

    changed, second, _ = _run(api, desired, state)
    assert changed is False
    assert api.adds == 1
    assert second[0]["inbound"]["id"] == 101


def test_legacy_reality_dest_is_migrated_without_rotating_material() -> None:
    api = FakeApi()
    desired = {"instances": [_xhttp_instance(8443)]}
    _, _, state = _run(api, desired)
    stream = MODULE._as_object(api.inbounds[0]["streamSettings"])
    stream["realitySettings"]["dest"] = stream["realitySettings"].pop("target")
    api.inbounds[0]["streamSettings"] = stream

    changed, _, migrated_state = _run(api, desired, state)

    assert changed is True
    assert api.updates == 1
    migrated = MODULE._as_object(api.inbounds[0]["streamSettings"])
    assert migrated["realitySettings"]["target"] == "target.example:443"
    assert "dest" not in migrated["realitySettings"]
    assert migrated["realitySettings"]["privateKey"] == "private-key"
    assert migrated["realitySettings"]["shortIds"] == ["0123456789abcdef"]
    assert migrated_state == state

    changed, _, _ = _run(api, desired, migrated_state)
    assert changed is False
    assert api.updates == 1


def test_reality_fingerprint_change_updates_managed_inbound() -> None:
    api = FakeApi()
    initial = _xhttp_instance(8443)
    _run(api, {"instances": [initial]})

    desired = _xhttp_instance(8443)
    desired["inbound"]["reality"]["fingerprint"] = "firefox"
    changed, _, _ = _run(api, {"instances": [desired]})

    assert changed is True
    assert api.updates == 1
    stream = MODULE._as_object(api.inbounds[0]["streamSettings"])
    assert stream["realitySettings"]["settings"]["fingerprint"] == "firefox"


def test_tls_metadata_uses_declared_client_fingerprint() -> None:
    instance = {
        "instance_id": "node-grpc",
        "inbound": {
            "network": "grpc",
            "security": "tls",
            "public": {"host": "node.example", "port": 9443},
            "tls": {"sni": "node.example"},
            "grpc": {"service_name": "balagan-grpc", "multi_mode": False},
            "client": {"fingerprint": "firefox"},
        },
    }

    stream, _ = MODULE._build_stream(
        instance,
        {},
        {},
        "/unused/xray",
        "/cert.pem",
        "/key.pem",
    )

    assert stream["tlsSettings"]["settings"]["fingerprint"] == "firefox"


def test_hysteria2_stream_and_secret_are_stable() -> None:
    instance = {
        "instance_id": "node-hysteria2",
        "profile": "hysteria2",
        "inbound": {
            "id": 0,
            "protocol": "hysteria",
            "listen": {"host": "0.0.0.0", "port": 5443},
            "public": {"host": "node.example", "port": 5443},
            "network": "hysteria",
            "security": "tls",
            "hysteria": {"version": 2, "udp_idle_timeout": 60},
            "tls": {"sni": "node.example"},
            "client": {"fingerprint": "chrome"},
        },
    }
    api = FakeApi()
    changed, resolved, state = _run(api, {"instances": [instance]})
    assert changed is True
    stream = MODULE._as_object(api.inbounds[0]["streamSettings"])
    assert stream["hysteriaSettings"] == {"version": 2, "udpIdleTimeout": 60}
    assert stream["tlsSettings"]["alpn"] == ["h3"]
    password = stream["finalmask"]["udp"][0]["settings"]["password"]
    assert len(password) >= 24
    assert resolved[0]["inbound"]["hysteria"]["salamander_password"] == password

    changed, _, second_state = _run(api, {"instances": [instance]}, state)
    assert changed is False
    assert second_state == state


def test_trojan_payload_has_only_protocol_settings() -> None:
    instance = {
        "instance_id": "node-trojan-grpc",
        "profile": "trojan-grpc",
        "inbound": {
            "id": 0,
            "protocol": "trojan",
            "listen": {"host": "0.0.0.0", "port": 6443},
            "public": {"host": "node.example", "port": 6443},
            "network": "grpc",
            "security": "tls",
            "grpc": {"service_name": "service", "multi_mode": False},
            "tls": {"sni": "node.example"},
        },
    }
    api = FakeApi()
    _run(api, {"instances": [instance]})
    settings = MODULE._as_object(api.inbounds[0]["settings"])
    assert settings == {"clients": []}


def test_cdn_xhttp_settings_keep_supported_padding_and_omit_empty_values() -> None:
    instance = {
        "instance_id": "node-xhttp-cdn",
        "profile": "xhttp-cdn",
        "inbound": {
            "network": "xhttp",
            "security": "none",
            "public": {"host": "cdn.example", "port": 443},
            "xhttp": {
                "path": "/api-test",
                "host": "",
                "mode": "packet-up",
                "scMaxBufferedPosts": 30,
                "scMaxEachPostBytes": "",
                "scStreamUpServerSecs": "",
                "noSSEHeader": False,
                "xPaddingBytes": "100-1000",
                "xPaddingObfsMode": True,
                "xPaddingKey": "dc",
                "xPaddingHeader": "X-Cache",
                "xPaddingPlacement": "queryInHeader",
                "xPaddingMethod": "tokenish",
                "uplinkHTTPMethod": "OPTIONS",
            },
            "client": {"alpn": "h2", "fingerprint": "firefox"},
        },
    }

    stream, _ = MODULE._build_stream(
        instance,
        {},
        {},
        "/unused/xray",
        "/cert.pem",
        "/key.pem",
    )

    assert stream["xhttpSettings"] == {
        "path": "/api-test",
        "mode": "packet-up",
        "scMaxBufferedPosts": 30,
        "noSSEHeader": False,
        "xPaddingBytes": "100-1000",
        "xPaddingObfsMode": True,
        "xPaddingKey": "dc",
        "xPaddingHeader": "X-Cache",
        "xPaddingPlacement": "queryInHeader",
        "xPaddingMethod": "tokenish",
        "uplinkHTTPMethod": "OPTIONS",
    }
    assert stream["externalProxy"] == [
        {
            "forceTls": "tls",
            "dest": "cdn.example",
            "port": 443,
            "remark": "",
            "sni": "cdn.example",
            "fingerprint": "firefox",
            "alpn": ["h2"],
        }
    ]


def test_cdn_defaults_to_options_with_older_private_inventory() -> None:
    instance = {
        "profile": "xhttp-cdn",
        "inbound": {
            "network": "xhttp",
            "security": "none",
            "public": {"host": "cdn.example", "port": 443},
            "xhttp": {"path": "/api-test", "mode": "packet-up"},
        },
    }

    stream, _ = MODULE._build_stream(
        instance, {}, {}, "/unused/xray", "/cert.pem", "/key.pem"
    )

    assert stream["xhttpSettings"]["uplinkHTTPMethod"] == "OPTIONS"


def test_cdn_xhttp_keeps_advanced_transport_settings_without_defaults() -> None:
    xhttp = {
        "path": "/yandex-origin",
        "mode": "packet-up",
        "noGRPCHeader": True,
        "noSSEHeader": True,
        "seqKey": "chunk_id",
        "seqPlacement": "query",
        "serverMaxHeaderBytes": 32768,
        "uplinkDataKey": "data",
        "uplinkDataPlacement": "cookie",
        "uplinkHTTPMethod": "GET",
        "xPaddingBytes": "100-1000",
        "xPaddingHeader": "X-Velichnik",
        "xPaddingKey": "call-id",
        "xPaddingMethod": "tokenish",
        "xPaddingObfsMode": True,
        "xPaddingPlacement": "queryInHeader",
        "xmux": {
            "cMaxReuseTimes": "1000",
            "hKeepAlivePeriod": 20000,
            "hMaxRequestTimes": "600-900",
            "hMaxReusableSecs": "300-600",
            "maxConcurrency": "16-32",
            "maxConnections": 0,
        },
    }
    instance = {
        "profile": "xhttp-cdn",
        "inbound": {
            "network": "xhttp",
            "security": "none",
            "public": {"host": "cdn.example", "port": 443},
            "xhttp": xhttp,
            "client": {"alpn": "h2", "fingerprint": "random"},
            "sockopt": {
                "tcpcongestion": "bbr",
                "trustedXForwardedFor": ["CF-Connecting-IP"],
            },
        },
    }

    stream, _ = MODULE._build_stream(
        instance, {}, {}, "/unused/xray", "/cert.pem", "/key.pem"
    )

    assert stream["xhttpSettings"] == xhttp
    assert "scMaxBufferedPosts" not in stream["xhttpSettings"]
    assert stream["sockopt"] == instance["inbound"]["sockopt"]


def test_cdn_xhttp_trusts_forwarded_for_from_loopback_proxy_idempotently() -> None:
    instance = _xhttp_instance(8003)
    instance["instance_id"] = "node-xhttp-cdn"
    instance["profile"] = "xhttp-cdn"
    instance["inbound"]["listen"] = {"host": "127.0.0.1", "port": 8003}
    instance["inbound"]["public"] = {"host": "cdn.example", "port": 443}
    instance["inbound"]["security"] = "none"
    instance["inbound"].pop("reality")
    instance["inbound"]["sockopt"] = {
        "trustedXForwardedFor": ["X-Forwarded-For"]
    }
    api = FakeApi()

    changed, _, state = _run(api, {"instances": [instance]})
    assert changed is True
    stream = MODULE._as_object(api.inbounds[0]["streamSettings"])
    assert stream["sockopt"] == {
        "trustedXForwardedFor": ["X-Forwarded-For"]
    }

    changed, _, _ = _run(api, {"instances": [instance]}, state)
    assert changed is False


def test_cdn_external_proxy_change_updates_existing_inbound() -> None:
    instance = _xhttp_instance(8003)
    instance["instance_id"] = "node-xhttp-cdn"
    instance["profile"] = "xhttp-cdn"
    instance["inbound"]["listen"] = {"host": "127.0.0.1", "port": 8003}
    instance["inbound"]["public"] = {"host": "cdn.example", "port": 443}
    instance["inbound"]["security"] = "none"
    instance["inbound"].pop("reality")
    api = FakeApi()

    _, _, state = _run(api, {"instances": [instance]})
    stream = MODULE._as_object(api.inbounds[0]["streamSettings"])
    stream.pop("externalProxy")
    api.inbounds[0]["streamSettings"] = stream

    changed, _, _ = _run(api, {"instances": [instance]}, state)

    assert changed is True
    assert api.updates == 1


def test_invalid_forwarded_for_header_name_is_rejected() -> None:
    instance = _xhttp_instance(8003)
    instance["inbound"]["sockopt"] = {
        "trustedXForwardedFor": ["X-Forwarded-For\r\nInjected"]
    }

    with pytest.raises(MODULE.EnsureError, match="valid HTTP header names"):
        _run(FakeApi(), {"instances": [instance]})


def test_tcp_liveness_sockopts_are_managed_idempotently() -> None:
    instance = _xhttp_instance(8443)
    instance["inbound"]["sockopt"] = {
        "tcpKeepAliveIdle": 30,
        "tcpKeepAliveInterval": 15,
        "tcpUserTimeout": 30000,
    }
    api = FakeApi()

    changed, _, state = _run(api, {"instances": [instance]})
    assert changed is True
    stream = MODULE._as_object(api.inbounds[0]["streamSettings"])
    assert stream["sockopt"] == instance["inbound"]["sockopt"]

    changed, _, _ = _run(api, {"instances": [instance]}, state)
    assert changed is False


@pytest.mark.parametrize("value", [0, -1, True, "30"])
def test_invalid_tcp_liveness_sockopt_is_rejected(value: object) -> None:
    instance = _xhttp_instance(8443)
    instance["inbound"]["sockopt"] = {"tcpKeepAliveIdle": value}

    with pytest.raises(MODULE.EnsureError, match="positive integer"):
        _run(FakeApi(), {"instances": [instance]})


@pytest.mark.parametrize("profile", ["xhttp-direct", "xhttp-cdn"])
def test_xhttp_padding_change_updates_existing_inbound(profile: str) -> None:
    api = FakeApi()
    initial = _xhttp_instance(8443)
    initial["profile"] = profile
    if profile == "xhttp-cdn":
        initial["instance_id"] = "node-xhttp-cdn"
        initial["inbound"]["listen"] = {"host": "127.0.0.1", "port": 8003}
        initial["inbound"]["public"] = {"host": "cdn.example", "port": 443}
        initial["inbound"]["security"] = "none"
        initial["inbound"].pop("reality")
    initial["inbound"]["xhttp"].update(
        {
            "scMaxBufferedPosts": 30,
            "noSSEHeader": False,
            "xPaddingBytes": "100-1000",
            "xPaddingObfsMode": True,
            "xPaddingKey": "dc",
            "xPaddingHeader": "X-Cache",
            "xPaddingPlacement": "queryInHeader",
            "xPaddingMethod": "tokenish",
        }
    )
    _run(api, {"instances": [initial]})

    desired = _xhttp_instance(8443)
    desired["profile"] = profile
    if profile == "xhttp-cdn":
        desired["instance_id"] = "node-xhttp-cdn"
        desired["inbound"]["listen"] = {"host": "127.0.0.1", "port": 8003}
        desired["inbound"]["public"] = {"host": "cdn.example", "port": 443}
        desired["inbound"]["security"] = "none"
        desired["inbound"].pop("reality")
    desired["inbound"]["xhttp"].update(initial["inbound"]["xhttp"])
    desired["inbound"]["xhttp"]["xPaddingMethod"] = "updated-tokenish"
    changed, _, _ = _run(api, {"instances": [desired]})

    assert changed is True
    assert api.updates == 1
    stream = MODULE._as_object(api.inbounds[0]["streamSettings"])
    assert stream["xhttpSettings"]["xPaddingMethod"] == "updated-tokenish"


def test_port_migration_preserves_existing_clients() -> None:
    desired = {"instances": [_xhttp_instance(8443)]}
    api = FakeApi()
    _run(api, {"instances": [_xhttp_instance(443)]})
    api.inbounds[0]["settings"] = '{"clients":[{"id":"existing-user"}]}'

    changed, resolved, _ = _run(api, desired)
    assert changed is True
    assert api.updates == 1
    assert api.inbounds[0]["port"] == 8443
    assert "existing-user" in api.inbounds[0]["settings"]
    assert resolved[0]["inbound"]["public"]["port"] == 8443


def test_disabled_declaration_disables_existing_inbound_without_deleting_it() -> None:
    api = FakeApi()
    instance = _xhttp_instance(8443)
    _run(api, {"instances": [instance]})

    instance["enabled"] = False
    changed, resolved, state = _run(api, {"instances": [instance]})

    assert changed is True
    assert api.updates == 1
    assert api.inbounds[0]["enable"] is False
    assert resolved == []
    assert state == {"instances": {}}


def test_legacy_xui_remark_is_reused_while_core_instance_id_stays_stable() -> None:
    legacy = _xhttp_instance(443)
    legacy["instance_id"] = "balagan-xhttp-direct"
    api = FakeApi()
    _run(api, {"instances": [legacy]})

    desired = _xhttp_instance(8443)
    desired["instance_id"] = "canary-ru-01-xhttp-direct"
    desired["xui_remark"] = "balagan-xhttp-direct"
    changed, resolved, _ = _run(api, {"instances": [desired]})

    assert changed is True
    assert api.adds == 1
    assert api.updates == 1
    assert api.inbounds[0]["remark"] == "balagan-xhttp-direct"
    assert resolved[0]["instance_id"] == "canary-ru-01-xhttp-direct"
    assert resolved[0]["inbound"]["id"] == 101

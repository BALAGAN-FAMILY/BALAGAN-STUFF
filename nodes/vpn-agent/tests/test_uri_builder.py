import json
from urllib.parse import parse_qs, unquote, urlparse

import pytest

from vpn_agent.config import (
    ClientParams,
    Endpoint,
    GrpcParams,
    InboundConfig,
    RealityParams,
    TlsParams,
    WebSocketParams,
    XHttpParams,
)
from vpn_agent.uri_builder import UnsupportedNetworkError, build_client_uri

UUID = "550e8400-e29b-41d4-a716-446655440000"


def test_websocket_tls_uri_preserves_uk_runtime_support():
    inbound = InboundConfig(
        id=6,
        protocol="vless",
        listen=Endpoint(host="127.0.0.1", port=8004),
        public=Endpoint(host="cdn.example", port=443),
        network="ws",
        security="tls",
        websocket=WebSocketParams(path="/vpn stream", host="origin.example"),
        tls=TlsParams(sni="cdn.example"),
    )
    parsed = urlparse(build_client_uri(UUID, "uk-ws", inbound))
    query = parse_qs(parsed.query)
    assert parsed.hostname == "cdn.example"
    assert query["type"] == ["ws"]
    assert query["host"] == ["origin.example"]
    assert query["path"] == ["/vpn stream"]
    assert query["security"] == ["tls"]
    assert query["sni"] == ["cdn.example"]


def test_websocket_requires_parameters():
    inbound = InboundConfig(
        id=6,
        protocol="vless",
        listen=Endpoint(host="127.0.0.1", port=8004),
        public=Endpoint(host="cdn.example", port=443),
        network="ws",
        security="tls",
    )
    with pytest.raises(UnsupportedNetworkError):
        build_client_uri(UUID, "uk-ws", inbound)


def test_reality_uri():
    inbound = InboundConfig(
        id=5,
        protocol="vless",
        listen=Endpoint(host="0.0.0.0", port=443),
        public=Endpoint(host="de.balaganet.site", port=443),
        network="tcp",
        security="reality",
        reality=RealityParams(
            sni="www.microsoft.com",
            fingerprint="chrome",
            public_key="PBK123",
            short_id="AB12",
        ),
        client=ClientParams(flow="xtls-rprx-vision"),
    )

    uri = build_client_uri(UUID, "de01-vless", inbound)

    parsed = urlparse(uri)
    assert parsed.scheme == "vless"
    assert parsed.username == UUID
    assert parsed.hostname == "de.balaganet.site"
    assert parsed.port == 443

    qs = parse_qs(parsed.query)
    assert qs["type"] == ["tcp"]
    assert qs["security"] == ["reality"]
    assert qs["sni"] == ["www.microsoft.com"]
    assert qs["fp"] == ["chrome"]
    assert qs["pbk"] == ["PBK123"]
    assert qs["sid"] == ["AB12"]
    assert qs["flow"] == ["xtls-rprx-vision"]
    assert parsed.fragment == "de01-vless"


def test_xhttp_cdn_uri_encodes_path():
    inbound = InboundConfig(
        id=14,
        protocol="vless",
        listen=Endpoint(host="127.0.0.1", port=8003),
        public=Endpoint(host="amst1.balaganet.site", port=443),
        network="xhttp",
        security="none",
        xhttp=XHttpParams(path="/api-test", mode="auto"),
    )

    uri = build_client_uri(UUID, "ams01-cdn", inbound)
    parsed = urlparse(uri)
    qs = parse_qs(parsed.query)

    assert parsed.hostname == "amst1.balaganet.site"
    assert qs["type"] == ["xhttp"]
    assert qs["path"] == ["/api-test"]
    assert qs["mode"] == ["auto"]
    assert qs["host"] == ["amst1.balaganet.site"]
    # listen-адрес не должен утечь в клиентскую ссылку (раздел 6, 14 ТЗ)
    assert "127.0.0.1" not in uri
    assert "8003" not in uri


def test_xhttp_cdn_archive_compatible_uri_is_exact():
    extra = {
        "mode": "packet-up",
        "scMaxBufferedPosts": 30,
        "scMaxEachPostBytes": 1000000,
        "scMinPostsIntervalMs": 30,
        "uplinkHTTPMethod": "OPTIONS",
        "xPaddingHeader": "X-Cache",
        "xPaddingKey": "dc",
        "xPaddingMethod": "tokenish",
        "xPaddingObfsMode": True,
        "xPaddingPlacement": "queryInHeader",
    }
    inbound = InboundConfig(
        id=14,
        protocol="vless",
        listen=Endpoint(host="127.0.0.1", port=8003),
        public=Endpoint(host="cdn.example", port=443),
        network="xhttp",
        security="none",
        xhttp=XHttpParams(path="/api-test", mode="packet-up"),
        client=ClientParams(
            flow="",
            security="tls",
            alpn="h2",
            fingerprint="firefox",
            extra=extra,
            extra_encoding="double",
            include_encryption=False,
            encode_path=False,
            label="dura",
        ),
    )

    uri = build_client_uri(UUID, "ignored-agent-id", inbound)
    parsed = urlparse(uri)
    query = parse_qs(parsed.query, keep_blank_values=True)

    assert uri.startswith(
        f"vless://{UUID}@cdn.example:443?flow=&type=xhttp&host=cdn.example"
        "&path=/api-test&mode=packet-up&extra=%257B"
    )
    assert "encryption=" not in uri
    assert parsed.fragment == "dura"
    assert json.loads(unquote(query["extra"][0])) == extra


def test_grpc_uri():
    inbound = InboundConfig(
        id=7,
        protocol="vless",
        listen=Endpoint(host="127.0.0.1", port=8004),
        public=Endpoint(host="de.balaganet.site", port=443),
        network="grpc",
        security="tls",
        grpc=GrpcParams(service_name="mygrpc", multi_mode=False),
        tls=TlsParams(sni="de.balaganet.site"),
    )

    uri = build_client_uri(UUID, "de01-grpc", inbound)
    parsed = urlparse(uri)
    qs = parse_qs(parsed.query)

    assert qs["type"] == ["grpc"]
    assert qs["serviceName"] == ["mygrpc"]
    assert qs["mode"] == ["gun"]
    assert qs["sni"] == ["de.balaganet.site"]


def test_grpc_multi_mode():
    inbound = InboundConfig(
        id=7,
        protocol="vless",
        listen=Endpoint(host="127.0.0.1", port=8004),
        public=Endpoint(host="de.balaganet.site", port=443),
        network="grpc",
        security="none",
        grpc=GrpcParams(service_name="svc name/weird", multi_mode=True),
    )

    uri = build_client_uri(UUID, "agent", inbound)
    qs = parse_qs(urlparse(uri).query)
    assert qs["mode"] == ["multi"]
    assert qs["serviceName"] == ["svc name/weird"]


def test_unsupported_network_raises():
    inbound = InboundConfig(
        id=1,
        protocol="vless",
        listen=Endpoint(host="0.0.0.0", port=1),
        public=Endpoint(host="h", port=1),
        network="quic",
        security="none",
    )
    with pytest.raises(UnsupportedNetworkError):
        build_client_uri(UUID, "agent", inbound)


def test_xhttp_without_params_raises():
    inbound = InboundConfig(
        id=1,
        protocol="vless",
        listen=Endpoint(host="0.0.0.0", port=1),
        public=Endpoint(host="h", port=1),
        network="xhttp",
        security="none",
        xhttp=None,
    )
    with pytest.raises(UnsupportedNetworkError):
        build_client_uri(UUID, "agent", inbound)

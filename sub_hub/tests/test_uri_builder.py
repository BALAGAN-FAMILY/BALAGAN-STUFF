"""Unit-тесты построения VLESS URI."""
from urllib.parse import unquote

from app.backend_client import NodeData
from app.uri_builder import build_vless_uri


def _make_node(**kwargs) -> NodeData:
    defaults = {
        "display_name": "Test Node",
        "host": "1.2.3.4",
        "xray_port": 443,
        "reality_pbk": "test-pbk",
        "reality_sid": "test-sid",
        "reality_sni": "www.microsoft.com",
        "reality_fp": "chrome",
        "flow": "xtls-rprx-vision",
        "xray_uuid": "abc-uuid-123",
    }
    return NodeData(**{**defaults, **kwargs})


def test_vless_uri_starts_with_vless_scheme():
    uri = build_vless_uri(_make_node())
    assert uri.startswith("vless://")


def test_vless_uri_contains_uuid_and_host():
    node = _make_node(xray_uuid="my-uuid", host="5.5.5.5", xray_port=8443)
    uri = build_vless_uri(node)
    assert "my-uuid@5.5.5.5:8443" in uri


def test_vless_uri_contains_reality_params():
    node = _make_node(reality_pbk="my-pbk", reality_sid="my-sid", reality_sni="my.sni.com")
    uri = build_vless_uri(node)
    assert "security=reality" in uri
    assert "pbk=my-pbk" in uri
    assert "sid=my-sid" in uri
    assert "sni=my.sni.com" in uri


def test_vless_uri_contains_flow_and_type():
    uri = build_vless_uri(_make_node(flow="xtls-rprx-vision"))
    assert "flow=xtls-rprx-vision" in uri
    assert "type=tcp" in uri


def test_vless_uri_contains_required_encryption_param():
    uri = build_vless_uri(_make_node())
    assert "encryption=none" in uri


def test_vless_uri_fragment_is_display_name():
    node = _make_node(display_name="Simple Name")
    uri = build_vless_uri(node)
    fragment = uri.split("#", 1)[-1]
    assert unquote(fragment) == "Simple Name"


def test_vless_uri_encodes_emoji_in_fragment():
    node = _make_node(display_name="Европа 🇳🇱")
    uri = build_vless_uri(node)
    fragment = uri.split("#", 1)[-1]
    # Fragment must be URL-encoded (no raw emoji or cyrillic)
    assert "🇳🇱" not in fragment
    assert unquote(fragment) == "Европа 🇳🇱"


def test_vless_uri_full_format():
    node = _make_node(
        xray_uuid="test-uuid",
        host="185.74.46.72",
        xray_port=8443,
        reality_sni="www.microsoft.com",
        reality_pbk="9Vyk6rSpbc",
        reality_sid="56c083",
        reality_fp="chrome",
        flow="xtls-rprx-vision",
        display_name="NL",
    )
    uri = build_vless_uri(node)
    expected_prefix = "vless://test-uuid@185.74.46.72:8443?"
    assert uri.startswith(expected_prefix)
    assert uri.endswith("#NL")

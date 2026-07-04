"""Интеграционные тесты роутера Sub Hub (respx mock для Backend HTTP calls)."""
import base64
import json

import pytest
import respx
from httpx import AsyncClient, Response


@pytest.fixture(autouse=True)
async def mock_backend(test_bundle, empty_bundle):
    """Мок Backend API: /internal/v1/subscription-bundle/{token}."""
    async with respx.mock(base_url="http://backend.test", assert_all_called=False) as mock:
        # valid token → bundle with nodes
        mock.get("/internal/v1/subscription-bundle/valid-token").mock(
            return_value=Response(200, json=test_bundle)
        )
        # multi-node token
        mock.get("/internal/v1/subscription-bundle/multi-token").mock(
            side_effect=lambda _req: Response(200, json={
                "user_id": "00000000-0000-0000-0000-000000000002",
                "expires_at": "2026-12-01T00:00:00+00:00",
                "nodes": [
                    {
                        "display_name": "NL", "host": "1.1.1.1", "xray_port": 443,
                        "reality_pbk": "pbk1", "reality_sid": "sid1",
                        "reality_sni": "sni1.com", "reality_fp": "chrome",
                        "flow": "xtls-rprx-vision", "xray_uuid": "uuid-nl",
                    },
                    {
                        "display_name": "DE", "host": "2.2.2.2", "xray_port": 443,
                        "reality_pbk": "pbk2", "reality_sid": "sid2",
                        "reality_sni": "sni2.com", "reality_fp": "firefox",
                        "flow": "xtls-rprx-vision", "xray_uuid": "uuid-de",
                    },
                ],
            })
        )
        # empty bundle → no active subscription
        mock.get("/internal/v1/subscription-bundle/empty-token").mock(
            return_value=Response(200, json=empty_bundle)
        )
        # invalid token → 404
        mock.get("/internal/v1/subscription-bundle/bad-token").mock(
            return_value=Response(404, json={"error": {"code": "user_not_found"}})
        )
        # token causing backend error
        mock.get("/internal/v1/subscription-bundle/error-token").mock(
            return_value=Response(500, json={"detail": "internal server error"})
        )
        yield mock


# ---------------------------------------------------------------------------
# Вспомогательная функция для respx.mock внутри теста
# ---------------------------------------------------------------------------

async def test_sub_returns_200_with_base64_body(client: AsyncClient):
    resp = await client.get("/sub/valid-token")
    assert resp.status_code == 200
    body = base64.b64decode(resp.text).decode()
    assert body.startswith("vless://")
    assert "abc123-uuid-here" in body


async def test_sub_response_content_type(client: AsyncClient):
    resp = await client.get("/sub/valid-token")
    assert "text/plain" in resp.headers["content-type"]


async def test_sub_headers_profile_title(client: AsyncClient):
    resp = await client.get("/sub/valid-token")
    assert resp.headers.get("profile-title") == "BALAGAN VPN"


async def test_sub_headers_update_interval(client: AsyncClient):
    resp = await client.get("/sub/valid-token")
    assert resp.headers.get("profile-update-interval") == "4"


async def test_sub_headers_subscription_userinfo_with_expiry(client: AsyncClient):
    resp = await client.get("/sub/valid-token")
    userinfo = resp.headers.get("subscription-userinfo", "")
    assert "expire=" in userinfo
    assert "upload=0" in userinfo


async def test_sub_multi_node_bundle_contains_all_nodes(client: AsyncClient):
    resp = await client.get("/sub/multi-token")
    assert resp.status_code == 200
    body = base64.b64decode(resp.text).decode()
    lines = body.strip().split("\n")
    assert len(lines) == 2
    assert any("uuid-nl" in line for line in lines)
    assert any("uuid-de" in line for line in lines)


async def test_sub_multi_node_vless_format(client: AsyncClient):
    resp = await client.get("/sub/multi-token")
    body = base64.b64decode(resp.text).decode()
    for line in body.strip().split("\n"):
        assert line.startswith("vless://")
        assert "security=reality" in line
        assert "encryption=none" in line
        assert "type=tcp" in line


async def test_sub_returns_404_for_invalid_token(client: AsyncClient):
    resp = await client.get("/sub/bad-token")
    assert resp.status_code == 404


async def test_sub_returns_403_for_no_active_nodes(client: AsyncClient):
    resp = await client.get("/sub/empty-token")
    assert resp.status_code == 403


async def test_sub_returns_503_on_backend_error(client: AsyncClient):
    resp = await client.get("/sub/error-token")
    assert resp.status_code == 503


async def test_sub_returns_503_on_backend_unavailable(client: AsyncClient):
    import httpx
    async with respx.mock(base_url="http://backend.test", assert_all_called=False) as mock:
        mock.get("/internal/v1/subscription-bundle/down-token").mock(
            side_effect=httpx.ConnectError("connection refused")
        )
        resp = await client.get("/sub/down-token")
    assert resp.status_code == 503


# ---------------------------------------------------------------------------
# GET /sub/{token}/qr
# ---------------------------------------------------------------------------

async def test_qr_returns_png(client: AsyncClient):
    resp = await client.get("/sub/valid-token/qr")
    assert resp.status_code == 200
    assert resp.headers["content-type"] == "image/png"
    # PNG magic bytes
    assert resp.content[:4] == b"\x89PNG"


async def test_qr_returns_404_for_invalid_token(client: AsyncClient):
    resp = await client.get("/sub/bad-token/qr")
    assert resp.status_code == 404


async def test_qr_returns_403_for_no_active_nodes(client: AsyncClient):
    resp = await client.get("/sub/empty-token/qr")
    assert resp.status_code == 403


async def test_qr_cache_control_no_store(client: AsyncClient):
    resp = await client.get("/sub/valid-token/qr")
    assert resp.headers.get("cache-control") == "no-store"


# ---------------------------------------------------------------------------
# GET /healthz
# ---------------------------------------------------------------------------

async def test_healthz(client: AsyncClient):
    resp = await client.get("/healthz")
    assert resp.status_code == 200
    assert resp.json() == {"status": "ok"}

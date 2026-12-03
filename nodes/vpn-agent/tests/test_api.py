import json
from dataclasses import replace
from pathlib import Path
from unittest.mock import MagicMock

import pytest
import yaml
from fastapi.testclient import TestClient

from vpn_agent.api import _select_native_client_uri, create_app
from vpn_agent.config import PublicProbeConfig, Settings, load_settings
from vpn_agent.xui_client import XUIClient, XUINotFoundError

UUID = "550e8400-e29b-41d4-a716-446655440000"
TOKEN = "bt-secret"
PANEL_URI = (
    f"vless://{UUID}@amst1.balaganet.site:443?encryption=none&"
    "extra=%7B%22mode%22%3A%22packet-up%22%7D&host=&mode=packet-up&"
    "path=%2Fapi-test&security=none&type=xhttp#native-panel-link"
)


def _write_yaml(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(yaml.safe_dump(data), encoding="utf-8")


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    base_dir = tmp_path / "vpn-agents"
    secrets_dir = base_dir / "secrets"
    secrets_dir.mkdir(parents=True)
    (secrets_dir / "backend_token").write_text(TOKEN, encoding="utf-8")

    _write_yaml(
        base_dir / "cdn" / "config.yml",
        {
            "agent": {"id": "ams01-cdn"},
            "backend": {
                "url": "https://api.balaganet.site",
                "token_file": str(secrets_dir / "backend_token"),
            },
            "heartbeat": {"enabled": False, "interval_seconds": 3600},
        },
    )
    _write_yaml(
        base_dir / "cdn" / "inbound.yml",
        {
            "inbound": {
                "id": 14,
                "protocol": "vless",
                "listen": {"host": "127.0.0.1", "port": 8003},
                "public": {"host": "amst1.balaganet.site", "port": 443},
                "network": "xhttp",
                "security": "none",
                "xhttp": {"path": "/api-test", "mode": "auto"},
            }
        },
    )

    xui_config_path = tmp_path / "xui_api_config.json"
    xui_config_path.write_text(
        json.dumps(
            {
                "api_token": "xtok",
                "port": 2053,
                "web_base_path": "abc",
                "local_api_url": "http://127.0.0.1:2053",
                "domain_name": "panel.example.com",
            }
        ),
        encoding="utf-8",
    )

    return load_settings(
        base_dir=base_dir, agent_type="cdn", xui_config_path=xui_config_path
    )


@pytest.fixture
def xui_mock() -> MagicMock:
    mock = MagicMock()
    mock.get_client_links.return_value = [PANEL_URI]
    return mock


@pytest.fixture
def client(settings, xui_mock) -> TestClient:
    app = create_app(settings, xui_mock)
    with TestClient(app) as c:
        yield c


def auth_headers(token: str = TOKEN) -> dict:
    return {"Authorization": f"Bearer {token}"}


@pytest.mark.parametrize(("action", "status"), [("disable", 200), ("enable", 404)])
def test_absent_client_disable_and_enable_with_real_xui_client(
    settings, requests_mock, action, status
):
    xui = XUIClient(
        settings.xui.local_api_url,
        settings.xui.api_token,
        web_base_path=settings.xui.web_base_path,
    )
    requests_mock.get(
        xui._url("/panel/api/inbounds/get/14"),
        json={"success": True, "obj": {"id": 14, "settings": {"clients": []}}},
    )
    with TestClient(create_app(settings, xui)) as client:
        response = client.post(f"/users/{UUID}/{action}", headers=auth_headers())
    assert response.status_code == status
    assert requests_mock.call_count == 1
    assert requests_mock.last_request.method == "GET"


def test_disable_still_rejects_missing_inbound(settings, requests_mock):
    xui = XUIClient(
        settings.xui.local_api_url,
        settings.xui.api_token,
        web_base_path=settings.xui.web_base_path,
    )
    requests_mock.get(xui._url("/panel/api/inbounds/get/14"), status_code=404)
    with TestClient(create_app(settings, xui)) as client:
        response = client.post(f"/users/{UUID}/disable", headers=auth_headers())
    assert response.status_code == 404


def test_health_requires_no_auth(client):
    resp = client.get("/health")
    assert resp.status_code == 200
    assert resp.json() == {"status": "ok"}


def test_health_checks_the_public_cdn_route(settings, xui_mock, monkeypatch):
    inbound = replace(
        settings.inbound,
        public_probe=PublicProbeConfig(
            url="https://cdn.example/api-test", expected_status=400
        ),
    )
    app = create_app(replace(settings, inbound=inbound), xui_mock)

    class Response:
        status_code = 400

    requested: list[str] = []

    def fake_get(url, **kwargs):
        requested.append(url)
        assert kwargs["allow_redirects"] is False
        return Response()

    monkeypatch.setattr("vpn_agent.api.requests.get", fake_get)
    with TestClient(app) as probe_client:
        response = probe_client.get("/health")

    assert response.status_code == 200
    assert requested == ["https://cdn.example/api-test"]


def test_health_reports_degraded_when_public_cdn_route_fails(
    settings, xui_mock, monkeypatch
):
    inbound = replace(
        settings.inbound,
        public_probe=PublicProbeConfig(
            url="https://cdn.example/api-test", expected_status=400
        ),
    )
    app = create_app(replace(settings, inbound=inbound), xui_mock)

    class Response:
        status_code = 502

    monkeypatch.setattr(
        "vpn_agent.api.requests.get", lambda *args, **kwargs: Response()
    )
    with TestClient(app) as probe_client:
        response = probe_client.get("/health")

    assert response.status_code == 503
    assert "expected 400" in response.json()["detail"]


def test_users_endpoint_requires_auth(client):
    resp = client.post("/users", json={"uuid": UUID})
    assert resp.status_code == 401


def test_users_endpoint_rejects_wrong_token(client):
    resp = client.post(
        "/users", json={"uuid": UUID}, headers=auth_headers("wrong-token")
    )
    assert resp.status_code == 401


def test_create_user_new_client(client, xui_mock):
    xui_mock.find_client.return_value = None
    resp = client.post("/users", json={"uuid": UUID}, headers=auth_headers())

    assert resp.status_code == 200
    body = resp.json()
    assert body["success"] is True
    assert body["uuid"] == UUID
    assert body["config"] == PANEL_URI
    xui_mock.add_client.assert_called_once_with(14, UUID, flow=None, protocol="vless")
    xui_mock.get_client_links.assert_called_once_with(UUID)


def test_selects_hysteria2_native_link(settings):
    inbound = settings.inbound
    object.__setattr__(inbound, "protocol", "hysteria")
    object.__setattr__(inbound, "network", "hysteria")
    object.__setattr__(
        inbound,
        "public",
        type(inbound.public)("amst1.balaganet.site", 5443),
    )
    uri = f"hysteria2://{UUID}@amst1.balaganet.site:5443?obfs=salamander#native"
    assert _select_native_client_uri([uri], UUID, settings) == uri


def test_selects_trojan_grpc_native_link(settings):
    inbound = settings.inbound
    object.__setattr__(inbound, "protocol", "trojan")
    object.__setattr__(inbound, "network", "grpc")
    object.__setattr__(
        inbound,
        "public",
        type(inbound.public)("amst1.balaganet.site", 6443),
    )
    uri = f"trojan://{UUID}@amst1.balaganet.site:6443?type=grpc#native"
    assert _select_native_client_uri([uri], UUID, settings) == uri


def test_create_user_is_idempotent(client, xui_mock):
    xui_mock.find_client.return_value = {"id": UUID, "email": "x", "enable": True}
    resp = client.post("/users", json={"uuid": UUID}, headers=auth_headers())

    assert resp.status_code == 200
    xui_mock.add_client.assert_not_called()
    xui_mock.set_client_enabled.assert_not_called()
    xui_mock.get_client_links.assert_called_once_with("x")


def test_create_user_reenables_existing_disabled_client(client, xui_mock):
    xui_mock.find_client.return_value = {"id": UUID, "email": "x", "enable": False}

    resp = client.post("/users", json={"uuid": UUID}, headers=auth_headers())

    assert resp.status_code == 200
    xui_mock.add_client.assert_not_called()
    xui_mock.set_client_enabled.assert_called_once_with(14, UUID, True)


def test_create_user_rejects_invalid_uuid(client):
    resp = client.post("/users", json={"uuid": "not-a-uuid"}, headers=auth_headers())
    assert resp.status_code == 422


def test_get_user_not_found(client, xui_mock):
    xui_mock.find_client.return_value = None
    resp = client.get(f"/users/{UUID}", headers=auth_headers())
    assert resp.status_code == 404


def test_get_user_found(client, xui_mock):
    xui_mock.find_client.return_value = {"id": UUID, "email": "u1", "enable": False}
    resp = client.get(f"/users/{UUID}", headers=auth_headers())
    assert resp.status_code == 200
    assert resp.json() == {
        "success": True,
        "uuid": UUID,
        "email": "u1",
        "enabled": False,
    }


def test_delete_user(client, xui_mock):
    resp = client.delete(f"/users/{UUID}", headers=auth_headers())
    assert resp.status_code == 200
    xui_mock.delete_client.assert_called_once_with(14, UUID)


def test_delete_user_not_found_maps_to_404(client, xui_mock):
    xui_mock.delete_client.side_effect = XUINotFoundError("not found", status_code=404)
    resp = client.delete(f"/users/{UUID}", headers=auth_headers())
    assert resp.status_code == 404


def test_enable_disable_user(client, xui_mock):
    resp = client.post(f"/users/{UUID}/disable", headers=auth_headers())
    assert resp.status_code == 200
    xui_mock.set_client_enabled.assert_called_with(14, UUID, False)

    resp = client.post(f"/users/{UUID}/enable", headers=auth_headers())
    assert resp.status_code == 200
    xui_mock.set_client_enabled.assert_called_with(14, UUID, True)


def test_get_user_config_regenerates_from_current_inbound(client, xui_mock):
    xui_mock.find_client.return_value = {"id": UUID, "email": "u1", "enable": True}
    resp = client.get(f"/users/{UUID}/config", headers=auth_headers())
    assert resp.status_code == 200
    assert resp.json()["config"] == PANEL_URI
    xui_mock.get_client_links.assert_called_once_with("u1")


def test_get_user_config_selects_current_inbound_from_all_panel_links(client, xui_mock):
    xui_mock.find_client.return_value = {"id": UUID, "email": "u1", "enable": True}
    xui_mock.get_client_links.return_value = [
        f"vless://{UUID}@amst1.balaganet.site:10443?type=tcp#other",
        PANEL_URI,
        f"vless://{UUID}@amst1.balaganet.site:9443?type=grpc#other",
    ]

    resp = client.get(f"/users/{UUID}/config", headers=auth_headers())

    assert resp.status_code == 200
    assert resp.json()["config"] == PANEL_URI


def test_get_user_config_fails_instead_of_publishing_a_different_inbound(
    client, xui_mock
):
    xui_mock.find_client.return_value = {"id": UUID, "email": "u1", "enable": True}
    xui_mock.get_client_links.return_value = [
        f"vless://{UUID}@amst1.balaganet.site:10443?type=tcp#other"
    ]

    resp = client.get(f"/users/{UUID}/config", headers=auth_headers())

    assert resp.status_code == 502
    assert "share link" in resp.json()["detail"]


def test_info_endpoint(client):
    resp = client.get("/info", headers=auth_headers())
    assert resp.status_code == 200
    body = resp.json()
    assert body["agent_id"] == "ams01-cdn"
    assert body["inbound_id"] == 14


def test_traffic_endpoint_returns_absolute_client_counters(client, xui_mock):
    xui_mock.list_client_traffic.return_value = [
        {"uuid": UUID, "upload_bytes": 123, "download_bytes": 456}
    ]
    response = client.get("/traffic", headers=auth_headers())

    assert response.status_code == 200
    assert response.json() == {
        "success": True,
        "samples": [{"uuid": UUID, "upload_bytes": 123, "download_bytes": 456}],
    }


def test_legacy_v0_route_contract_is_frozen(settings, xui_mock):
    app = create_app(settings, xui_mock)
    contract_path = Path(__file__).resolve().parents[1] / "contracts/legacy-v0.json"
    contract = json.loads(contract_path.read_text(encoding="utf-8"))
    actual = {
        f"{method} {route.path}"
        for route in app.routes
        for method in route.methods
        if route.path
        not in {"/openapi.json", "/docs", "/docs/oauth2-redirect", "/redoc"}
    }
    assert actual == set(contract["routes"])

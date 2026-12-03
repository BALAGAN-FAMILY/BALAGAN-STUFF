import json

import pytest

from vpn_agent.xui_client import (
    XUIAPIError,
    XUIClient,
    XUIConnectionError,
    XUINotFoundError,
)

BASE = "http://127.0.0.1:2053"
WEB_BASE_PATH = "abc123"


@pytest.fixture
def client() -> XUIClient:
    return XUIClient(base_url=BASE, api_token="tok", web_base_path=WEB_BASE_PATH)


def _url(path: str) -> str:
    return f"{BASE}/{WEB_BASE_PATH}{path}"


def test_get_inbound_success(client, requests_mock):
    requests_mock.get(
        _url("/panel/api/inbounds/get/5"),
        json={"success": True, "obj": {"id": 5, "settings": "{}"}},
    )
    obj = client.get_inbound(5)
    assert obj["id"] == 5


def test_get_inbound_not_found_404(client, requests_mock):
    requests_mock.get(
        _url("/panel/api/inbounds/get/999"), status_code=404, text="not found"
    )
    with pytest.raises(XUINotFoundError):
        client.get_inbound(999)


def test_get_inbound_empty_obj_is_not_found(client, requests_mock):
    requests_mock.get(
        _url("/panel/api/inbounds/get/5"), json={"success": True, "obj": None}
    )
    with pytest.raises(XUINotFoundError):
        client.get_inbound(5)


def test_api_success_false_raises(client, requests_mock):
    requests_mock.get(
        _url("/panel/api/inbounds/get/5"),
        json={"success": False, "msg": "boom"},
    )
    with pytest.raises(XUIAPIError, match="boom"):
        client.get_inbound(5)


def test_connection_error_wrapped(client, requests_mock):
    import requests

    requests_mock.get(
        _url("/panel/api/inbounds/get/5"), exc=requests.ConnectionError("refused")
    )
    with pytest.raises(XUIConnectionError):
        client.get_inbound(5)


def test_authorization_header_sent(client, requests_mock):
    requests_mock.get(
        _url("/panel/api/inbounds/get/5"), json={"success": True, "obj": {"id": 5}}
    )
    client.get_inbound(5)
    assert requests_mock.last_request.headers["Authorization"] == "Bearer tok"


def test_find_client_parses_settings_string(client, requests_mock):
    settings = json.dumps(
        {"clients": [{"id": "uuid-1", "email": "u1", "enable": True}]}
    )
    requests_mock.get(
        _url("/panel/api/inbounds/get/5"),
        json={"success": True, "obj": {"id": 5, "settings": settings}},
    )
    found = client.find_client(5, "uuid-1")
    assert found["email"] == "u1"

    not_found = client.find_client(5, "uuid-missing")
    assert not_found is None


def test_get_client_links_returns_native_share_links(client, requests_mock):
    links = ["vless://uuid-1@node.example:10443?type=tcp#native"]
    requests_mock.get(
        _url("/panel/api/clients/links/user%20one%40example.com"),
        json={"success": True, "obj": links},
    )

    assert client.get_client_links("user one@example.com") == links


def test_get_client_links_rejects_malformed_response(client, requests_mock):
    requests_mock.get(
        _url("/panel/api/clients/links/u1"),
        json={"success": True, "obj": {"unexpected": "shape"}},
    )

    with pytest.raises(XUIAPIError, match="некорректный список"):
        client.get_client_links("u1")


def test_list_client_traffic_joins_stats_to_uuid_and_clamps_negative_values(
    client, requests_mock
):
    settings = json.dumps(
        {
            "clients": [
                {"id": "uuid-1", "email": "client-one"},
                {"id": "uuid-2", "email": "client-two"},
            ]
        }
    )
    requests_mock.get(
        _url("/panel/api/inbounds/get/5"),
        json={
            "success": True,
            "obj": {
                "id": 5,
                "settings": settings,
                "clientStats": [
                    {"email": "client-one", "up": 12, "down": 34},
                    {"email": "client-two", "up": -1, "down": None},
                    {"email": "orphan", "up": 999, "down": 999},
                ],
            },
        },
    )

    assert client.list_client_traffic(5) == [
        {"uuid": "uuid-1", "upload_bytes": 12, "download_bytes": 34},
        {"uuid": "uuid-2", "upload_bytes": 0, "download_bytes": 0},
    ]


def test_add_client_sends_expected_payload(client, requests_mock):
    requests_mock.post(_url("/panel/api/inbounds/addClient"), json={"success": True})
    client.add_client(5, "uuid-1", email="uuid-1")

    sent = json.loads(requests_mock.last_request.json()["settings"])
    assert sent["clients"][0]["id"] == "uuid-1"
    assert sent["clients"][0]["enable"] is True


@pytest.mark.parametrize(
    ("protocol", "credential_key"),
    [("trojan", "password"), ("hysteria", "auth")],
)
def test_add_client_uses_protocol_credential(
    client, requests_mock, protocol, credential_key
):
    requests_mock.post(_url("/panel/api/inbounds/addClient"), json={"success": True})
    client.add_client(5, "uuid-1", protocol=protocol)

    sent = json.loads(requests_mock.last_request.json()["settings"])
    assert sent["clients"][0][credential_key] == "uuid-1"
    assert "id" not in sent["clients"][0]


@pytest.mark.parametrize("credential_key", ["auth", "password"])
def test_find_client_supports_non_vless_credentials(
    client, requests_mock, credential_key
):
    settings = json.dumps({"clients": [{credential_key: "uuid-1", "email": "u1"}]})
    requests_mock.get(
        _url("/panel/api/inbounds/get/5"),
        json={"success": True, "obj": {"id": 5, "settings": settings}},
    )
    assert client.find_client(5, "uuid-1")[credential_key] == "uuid-1"


def test_add_client_passes_vision_flow(client, requests_mock):
    requests_mock.post(_url("/panel/api/inbounds/addClient"), json={"success": True})
    client.add_client(5, "uuid-1", flow="xtls-rprx-vision")

    sent = json.loads(requests_mock.last_request.json()["settings"])
    assert sent["clients"][0]["flow"] == "xtls-rprx-vision"


def test_add_client_falls_back_to_global_clients_api(client, requests_mock):
    requests_mock.post(_url("/panel/api/inbounds/addClient"), status_code=404)
    requests_mock.post(_url("/panel/api/clients/add"), json={"success": True})

    client.add_client(5, "uuid-1", email="user-1")

    sent = requests_mock.last_request.json()
    assert sent["client"]["id"] == "uuid-1"
    assert sent["client"]["email"] == "user-1"
    assert sent["inboundIds"] == [5]


def test_set_client_enabled_updates_flag(client, requests_mock):
    settings = json.dumps(
        {"clients": [{"id": "uuid-1", "email": "u1", "enable": True}]}
    )
    requests_mock.get(
        _url("/panel/api/inbounds/get/5"),
        json={"success": True, "obj": {"id": 5, "settings": settings}},
    )
    requests_mock.post(
        _url("/panel/api/inbounds/updateClient/uuid-1"), json={"success": True}
    )

    client.set_client_enabled(5, "uuid-1", False)

    sent = json.loads(requests_mock.last_request.json()["settings"])
    assert sent["clients"][0]["enable"] is False


def test_set_client_enabled_missing_client_raises(client, requests_mock):
    requests_mock.get(
        _url("/panel/api/inbounds/get/5"),
        json={
            "success": True,
            "obj": {"id": 5, "settings": json.dumps({"clients": []})},
        },
    )
    with pytest.raises(XUINotFoundError):
        client.set_client_enabled(5, "ghost-uuid", True)


@pytest.mark.parametrize("settings", [{"clients": []}, '{"clients": []}'])
def test_disable_absent_client_is_read_only_success(client, requests_mock, settings):
    requests_mock.get(
        _url("/panel/api/inbounds/get/5"),
        json={"success": True, "obj": {"id": 5, "settings": settings}},
    )
    for _ in range(2):
        assert client.set_client_enabled(5, "ghost-uuid", False) == {
            "success": True,
            "already_absent": True,
        }
    assert all(r.method == "GET" for r in requests_mock.request_history)


@pytest.mark.parametrize("status", [404, 500])
def test_disable_never_hides_inbound_api_errors(client, requests_mock, status):
    requests_mock.get(_url("/panel/api/inbounds/get/5"), status_code=status)
    with pytest.raises(XUIAPIError):
        client.set_client_enabled(5, "ghost-uuid", False)
    assert requests_mock.call_count == 1


@pytest.mark.parametrize(
    "settings",
    [None, "broken json", {}, "{}", [], {"clients": None}, {"clients": [None]}],
)
def test_disable_never_treats_invalid_client_list_as_absence(
    client, requests_mock, settings
):
    requests_mock.get(
        _url("/panel/api/inbounds/get/5"),
        json={"success": True, "obj": {"id": 5, "settings": settings}},
    )
    with pytest.raises(XUIAPIError):
        client.set_client_enabled(5, "ghost-uuid", False)
    assert requests_mock.call_count == 1


def test_set_client_enabled_falls_back_to_global_clients_api(client, requests_mock):
    settings = {"clients": [{"id": "uuid-1", "email": "u1", "enable": True}]}
    requests_mock.get(
        _url("/panel/api/inbounds/get/5"),
        json={"success": True, "obj": {"id": 5, "settings": settings}},
    )
    requests_mock.post(_url("/panel/api/inbounds/updateClient/uuid-1"), status_code=404)
    requests_mock.post(
        _url("/panel/api/clients/update/u1?inboundIds=5"), json={"success": True}
    )

    client.set_client_enabled(5, "uuid-1", False)

    assert requests_mock.last_request.json()["enable"] is False


def test_delete_client(client, requests_mock):
    requests_mock.get(
        _url("/panel/api/inbounds/get/5"),
        json={
            "success": True,
            "obj": {
                "id": 5,
                "settings": {
                    "clients": [{"id": "uuid-1", "email": "user one", "enable": True}]
                },
            },
        },
    )
    requests_mock.post(
        _url("/panel/api/clients/user%20one/detach"), json={"success": True}
    )
    requests_mock.get(
        _url("/panel/api/clients/get/user%20one"),
        json={"success": True, "obj": {"inboundIds": [6]}},
    )
    client.delete_client(5, "uuid-1")
    assert requests_mock.request_history[-2].json() == {"inboundIds": [5]}
    assert requests_mock.last_request.path_url.endswith("/clients/get/user%20one")


def test_delete_client_removes_orphan_after_last_detach(client, requests_mock):
    requests_mock.get(
        _url("/panel/api/inbounds/get/5"),
        json={
            "success": True,
            "obj": {
                "id": 5,
                "settings": {
                    "clients": [{"id": "uuid-1", "email": "u1", "enable": True}]
                },
            },
        },
    )
    requests_mock.post(_url("/panel/api/clients/u1/detach"), json={"success": True})
    requests_mock.get(
        _url("/panel/api/clients/get/u1"),
        json={"success": True, "obj": {"inboundIds": []}},
    )
    requests_mock.post(_url("/panel/api/clients/del/u1"), json={"success": True})

    client.delete_client(5, "uuid-1")

    assert requests_mock.last_request.path_url.endswith("/clients/del/u1")


def test_delete_client_falls_back_to_global_clients_api(client, requests_mock):
    requests_mock.get(
        _url("/panel/api/inbounds/get/5"),
        json={
            "success": True,
            "obj": {
                "id": 5,
                "settings": {
                    "clients": [{"id": "uuid-1", "email": "user one", "enable": True}]
                },
            },
        },
    )
    requests_mock.post(_url("/panel/api/clients/user%20one/detach"), status_code=404)
    requests_mock.post(
        _url("/panel/api/clients/del/user%20one"), json={"success": True}
    )

    client.delete_client(5, "uuid-1")

    assert requests_mock.last_request.path_url.endswith("/clients/del/user%20one")

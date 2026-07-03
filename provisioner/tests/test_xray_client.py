"""Unit tests for 3x-ui wire payload compatibility."""
import json

import pytest
import respx
from httpx import Response

from app.xray_client import XrayClient
from app.xray_client.models import XrayClientInfo


@pytest.mark.respx(base_url="http://panel.test")
async def test_add_client_sends_numeric_tg_id(respx_mock):
    captured: dict = {}

    respx_mock.get("/").mock(
        return_value=Response(
            200,
            text='<html><meta name="csrf-token" content="csrf-test"></html>',
        )
    )
    respx_mock.post("/login").mock(
        return_value=Response(200, json={"success": True})
    )

    def add_handler(request):
        captured["body"] = json.loads(request.content)
        return Response(200, json={"success": True})

    respx_mock.post("/panel/api/clients/add").mock(side_effect=add_handler)
    respx_mock.get("/panel/api/inbounds/get/1").mock(
        return_value=Response(
            200,
            json={
                "success": True,
                "obj": {
                    "settings": json.dumps(
                        {
                            "clients": [
                                {
                                    "id": "actual-uuid",
                                    "email": "user@balagan.vpn",
                                    "enable": True,
                                    "expiryTime": 0,
                                    "limitIp": 2,
                                }
                            ]
                        }
                    )
                },
            },
        )
    )

    client = XrayClient("http://panel.test", "admin", "secret")
    try:
        uuid = await client.add_client(1, "user@balagan.vpn", limit_ip=2)
    finally:
        await client.close()

    assert uuid == "actual-uuid"
    assert captured["body"]["client"]["tgId"] == 0
    assert isinstance(captured["body"]["client"]["tgId"], int)


def test_client_info_accepts_object_uuid_shape():
    client = XrayClientInfo.from_dict(
        {
            "id": {"uuid": "object-shape-uuid"},
            "email": "user@balagan.vpn",
            "enable": True,
            "expiryTime": 0,
        }
    )

    assert client.xray_uuid == "object-shape-uuid"

from __future__ import annotations

from pathlib import Path

import httpx
import pytest

from node_agent.adapters import AdapterError, LegacyVpnAgentV0
from node_agent.descriptors import InboundDescriptor


def _descriptor(token_file: Path) -> InboundDescriptor:
    return InboundDescriptor(
        descriptor_version="1.0",
        instance_id="test-xhttp",
        inbound_type="xray-vless",
        profile="xhttp-direct",
        adapter="legacy_vpn_agent_v0",
        config_schema="balagan://schemas/inbounds/xhttp/1.0.0",
        capabilities=("user.create", "user.delete", "client_config.get"),
        base_url="http://127.0.0.1:9101",
        token_file=token_file,
    )


@pytest.mark.asyncio
async def test_legacy_adapter_maps_generic_commands_and_auth(tmp_path: Path) -> None:
    token = tmp_path / "token"
    token.write_text("local-token", encoding="utf-8")
    token.chmod(0o600)
    calls: list[tuple[str, str]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append((request.method, request.url.path))
        if request.url.path != "/health":
            assert request.headers["Authorization"] == "Bearer local-token"
        if request.url.path == "/users":
            assert request.read() == b'{"uuid":"00000000-0000-4000-8000-000000000001"}'
            return httpx.Response(
                200, json={"success": True, "config": "vless://synthetic"}
            )
        if request.url.path == "/traffic":
            return httpx.Response(
                200,
                json={
                    "success": True,
                    "samples": [
                        {
                            "uuid": "00000000-0000-4000-8000-000000000001",
                            "upload_bytes": 12,
                            "download_bytes": 34,
                        }
                    ],
                },
            )
        return httpx.Response(200, json={"success": True})

    client = httpx.AsyncClient(
        transport=httpx.MockTransport(handler), base_url="http://127.0.0.1:9101"
    )
    adapter = LegacyVpnAgentV0(_descriptor(token), client)
    await adapter.health()
    assert await adapter.traffic() == [
        {
            "uuid": "00000000-0000-4000-8000-000000000001",
            "upload_bytes": 12,
            "download_bytes": 34,
        }
    ]
    created = await adapter.execute(
        "user.upsert", "00000000-0000-4000-8000-000000000001"
    )
    await adapter.execute("user.disable", "00000000-0000-4000-8000-000000000001")
    await adapter.execute("user.enable", "00000000-0000-4000-8000-000000000001")
    config = await adapter.execute(
        "client_configs.get", "00000000-0000-4000-8000-000000000001"
    )
    assert created.client_config == "vless://synthetic"
    assert config.effect == "applied"
    assert calls == [
        ("GET", "/health"),
        ("GET", "/traffic"),
        ("POST", "/users"),
        ("POST", "/users/00000000-0000-4000-8000-000000000001/disable"),
        ("POST", "/users/00000000-0000-4000-8000-000000000001/enable"),
        ("GET", "/users/00000000-0000-4000-8000-000000000001/config"),
    ]
    await client.aclose()


@pytest.mark.asyncio
async def test_delete_absent_is_normalized_to_success(tmp_path: Path) -> None:
    token = tmp_path / "token"
    token.write_text("local-token", encoding="utf-8")
    token.chmod(0o600)
    client = httpx.AsyncClient(
        transport=httpx.MockTransport(lambda _request: httpx.Response(404)),
        base_url="http://127.0.0.1:9101",
    )
    adapter = LegacyVpnAgentV0(_descriptor(token), client)
    result = await adapter.execute(
        "user.delete", "00000000-0000-4000-8000-000000000001"
    )
    assert result.effect == "deleted"
    await client.aclose()


@pytest.mark.asyncio
async def test_legacy_5xx_is_retryable_and_unknown_command_is_permanent(
    tmp_path: Path,
) -> None:
    token = tmp_path / "token"
    token.write_text("local-token", encoding="utf-8")
    token.chmod(0o600)
    client = httpx.AsyncClient(
        transport=httpx.MockTransport(lambda _request: httpx.Response(503)),
        base_url="http://127.0.0.1:9101",
    )
    adapter = LegacyVpnAgentV0(_descriptor(token), client)
    with pytest.raises(AdapterError) as transient:
        await adapter.execute("user.upsert", "00000000-0000-4000-8000-000000000001")
    assert transient.value.retryable is True
    assert transient.value.code == "TEMPORARILY_UNAVAILABLE"

    with pytest.raises(AdapterError) as permanent:
        await adapter.execute(
            "protocol-specific-shell", "00000000-0000-4000-8000-000000000001"
        )
    assert permanent.value.retryable is False
    assert permanent.value.code == "UNSUPPORTED_CAPABILITY"
    await client.aclose()


@pytest.mark.asyncio
async def test_adapter_rejects_world_readable_local_token(tmp_path: Path) -> None:
    token = tmp_path / "token"
    token.write_text("local-token", encoding="utf-8")
    token.chmod(0o644)
    client = httpx.AsyncClient(
        transport=httpx.MockTransport(lambda _request: httpx.Response(200, json={})),
        base_url="http://127.0.0.1:9101",
    )
    adapter = LegacyVpnAgentV0(_descriptor(token), client)
    with pytest.raises(AdapterError, match="permissions") as error:
        await adapter.info()
    assert error.value.retryable is False
    await client.aclose()


@pytest.mark.asyncio
async def test_adapter_accepts_shared_group_read_only_token(tmp_path: Path) -> None:
    token = tmp_path / "token"
    token.write_text("local-token", encoding="utf-8")
    token.chmod(0o640)

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.headers["Authorization"] == "Bearer local-token"
        return httpx.Response(200, json={"agent_version": "0.1.0"})

    client = httpx.AsyncClient(
        transport=httpx.MockTransport(handler),
        base_url="http://127.0.0.1:9101",
    )
    adapter = LegacyVpnAgentV0(_descriptor(token), client)
    assert (await adapter.info())["agent_version"] == "0.1.0"
    await client.aclose()

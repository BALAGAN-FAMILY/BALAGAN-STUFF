import json
import traceback
from uuid import UUID

import httpx
import pytest

from family_bot.config import Settings
from family_bot.core_client import FamilyApiError, FamilyCoreClient


@pytest.mark.asyncio
async def test_scoped_client_create_list_and_revoke() -> None:
    seen: list[tuple[str, str, str | None, str | None]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(
            (
                request.method,
                request.url.path,
                request.headers.get("x-family-key"),
                request.headers.get("x-family-admin-id"),
            )
        )
        if request.method == "GET":
            return httpx.Response(200, json=[])
        return httpx.Response(200, json={"subscription_id": 5, "label": "mama"})

    client = FamilyCoreClient("https://core.example", "family-secret")
    await client.http.aclose()
    client.http = httpx.AsyncClient(
        base_url="https://core.example",
        headers={"X-Family-Key": "family-secret"},
        transport=httpx.MockTransport(handler),
    )
    try:
        assert (await client.create("mama", actor_telegram_id=123))["label"] == "mama"
        assert await client.list(actor_telegram_id=456) == []
        assert (await client.revoke(5, actor_telegram_id=123))["subscription_id"] == 5
        assert [item[1] for item in seen] == [
            "/api/v1/family/subscriptions",
            "/api/v1/family/subscriptions",
            "/api/v1/family/subscriptions/5/revoke",
        ]
        assert all(item[2] == "family-secret" for item in seen)
        assert [item[3] for item in seen] == ["123", "456", "123"]
        assert "X-Family-Admin-Id" not in client.http.headers
    finally:
        await client.close()


@pytest.mark.asyncio
async def test_client_does_not_expose_error_body() -> None:
    client = FamilyCoreClient("https://core.example", "family-secret")
    await client.http.aclose()
    client.http = httpx.AsyncClient(
        base_url="https://core.example",
        transport=httpx.MockTransport(
            lambda _: httpx.Response(409, json={"detail": "secret"})
        ),
    )
    try:
        with pytest.raises(FamilyApiError) as error:
            await client.create("mama", actor_telegram_id=123)
        assert error.value.status_code == 409
        assert "secret" not in str(error.value)
    finally:
        await client.close()


def test_admin_ids_are_required() -> None:
    settings = Settings(token="token", core_api_key="key", admin_ids="123,456")  # noqa: S106
    assert settings.allowed_admin_ids == {123, 456}
    with pytest.raises(ValueError):
        invalid = Settings(token="token", core_api_key="key", admin_ids="")  # noqa: S106
        _ = invalid.allowed_admin_ids


def test_rotation_settings_validate_source_and_poll_interval():
    values = {"token": "token", "core_api_key": "key", "admin_ids": "123,456"}
    settings = Settings(**values, rotation_source_name="node.example")
    assert settings.rotation_source_name == "node.example"
    for overrides in (
        {"rotation_source_name": "../admin"},
        {"rotation_source_name": "NODE_1"},
        {"rotation_poll_interval": 0},
        {"rotation_poll_interval": 301},
    ):
        with pytest.raises(ValueError):
            Settings(**values, **overrides)


@pytest.mark.asyncio
async def test_rotation_api_contract_headers_bodies_and_canonical_uuid() -> None:
    seen = []
    operation_id = str(UUID(int=1))

    def handler(request):
        seen.append(request)
        return httpx.Response(200, json={"id": operation_id, "stage": "confirmation"})

    client = FamilyCoreClient("https://core.example", "family-secret")
    await client.http.aclose()
    client.http = httpx.AsyncClient(
        base_url="https://core.example",
        headers={"X-Family-Key": "family-secret"},
        transport=httpx.MockTransport(handler),
    )
    try:
        await client.current_rotation(actor_telegram_id=123)
        await client.prepare_rotation(actor_telegram_id=456)
        await client.get_rotation(UUID(int=1).hex, actor_telegram_id=789)
        for action in ("start", "approve", "reject", "retry", "cancel", "recover"):
            await getattr(client, f"{action}_rotation")(
                operation_id, actor_telegram_id=123
            )
        base = "/api/v1/family/node-rotations"
        assert [(r.method, r.url.path) for r in seen] == [
            ("GET", base),
            ("POST", base + "/prepare"),
            ("GET", base + f"/{operation_id}"),
            *[
                ("POST", base + f"/{operation_id}/{a}")
                for a in (
                    "start",
                    "approve",
                    "reject",
                    "retry",
                    "cancel",
                    "recover",
                )
            ],
        ]
        assert dict(seen[0].url.params) == {"source_name": "neth1"}
        assert json.loads(seen[1].content) == {"source_name": "neth1"}
        for request in (seen[3], seen[5], seen[7], seen[8]):
            assert json.loads(request.content) == {"confirmed": True}
        assert not seen[4].content
        assert not seen[6].content
        assert [r.headers["X-Family-Admin-Id"] for r in seen[:3]] == [
            "123",
            "456",
            "789",
        ]
        assert all(r.headers["X-Family-Key"] == "family-secret" for r in seen)
        assert "X-Family-Admin-Id" not in client.http.headers
    finally:
        await client.close()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "operation_id", ["../admin", "https://evil.test", "1?path=admin"]
)
async def test_rotation_client_rejects_arbitrary_paths(operation_id):
    client = FamilyCoreClient("https://core.example", "family-secret")
    try:
        for action in (
            "get",
            "start",
            "approve",
            "reject",
            "retry",
            "cancel",
            "recover",
        ):
            with pytest.raises(ValueError):
                await getattr(client, f"{action}_rotation")(
                    operation_id, actor_telegram_id=123
                )
    finally:
        await client.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("actor", [True, 0, -1, 2**63, "123", None])
async def test_rotation_client_rejects_invalid_actor(actor):
    client = FamilyCoreClient("https://core.example", "family-secret")
    try:
        with pytest.raises(ValueError):
            await client.current_rotation(actor_telegram_id=actor)
    finally:
        await client.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("failure", ["timeout", "invalid_json", "http_error", "null"])
async def test_rotation_client_sanitizes_errors_and_accepts_empty_current(
    failure, caplog
):
    secret = "private-provider-and-subscription-secret"  # noqa: S105

    def handler(request):
        if failure == "timeout":
            raise httpx.ReadTimeout(secret, request=request)
        if failure == "invalid_json":
            return httpx.Response(200, text=secret)
        if failure == "null":
            return httpx.Response(200, content=b"null")
        return httpx.Response(502, json={"detail": secret})

    client = FamilyCoreClient("https://core.example", "family-secret")
    assert client.http.timeout.read == 10
    await client.http.aclose()
    client.http = httpx.AsyncClient(
        base_url="https://core.example", transport=httpx.MockTransport(handler)
    )
    try:
        if failure == "null":
            assert await client.current_rotation(actor_telegram_id=123) is None
        else:
            with pytest.raises(FamilyApiError) as exc:
                await client.current_rotation(actor_telegram_id=123)
            assert secret not in "".join(traceback.format_exception(exc.value))
        assert secret not in caplog.text
    finally:
        await client.close()

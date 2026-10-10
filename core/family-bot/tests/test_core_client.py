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

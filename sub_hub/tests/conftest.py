"""Общие фикстуры для тестов Sub Hub."""
import pytest
from httpx import ASGITransport, AsyncClient

from app.backend_client import BackendClient
from app.config import Settings, get_settings
from app.main import create_app

_TEST_BUNDLE = {
    "user_id": "00000000-0000-0000-0000-000000000001",
    "expires_at": "2026-12-01T00:00:00+00:00",
    "nodes": [
        {
            "display_name": "Европа 🇳🇱",
            "host": "185.74.46.72",
            "xray_port": 8443,
            "reality_pbk": "9Vyk6rSpbc-79KS96XQtUllBrn9PCTXuAjGmZdFNaGo",
            "reality_sid": "56c08323c7147423",
            "reality_sni": "www.microsoft.com",
            "reality_fp": "chrome",
            "flow": "xtls-rprx-vision",
            "xray_uuid": "abc123-uuid-here",
        }
    ],
}

_EMPTY_BUNDLE = {
    "user_id": "00000000-0000-0000-0000-000000000003",
    "expires_at": None,
    "nodes": [],
}


def _test_settings() -> Settings:
    return Settings(
        backend_internal_url="http://backend.test",
        public_base_url="http://hub.test:2097",
        app_env="test",
    )


@pytest.fixture
def test_bundle() -> dict:
    return _TEST_BUNDLE


@pytest.fixture
def empty_bundle() -> dict:
    return _EMPTY_BUNDLE


@pytest.fixture
async def client() -> AsyncClient:
    app = create_app()
    app.dependency_overrides[get_settings] = _test_settings
    # ASGITransport does not trigger lifespan; set app.state manually
    backend = BackendClient("http://backend.test")
    app.state.backend = backend
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as c:
        yield c
    await backend.close()

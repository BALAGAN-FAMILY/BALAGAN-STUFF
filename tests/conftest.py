import os
import time

import httpx
import pytest
from fastapi.testclient import TestClient

from apps.core_api.main import create_app as create_core_app
from apps.subscriptions_api.main import create_app as create_subscriptions_app


def create_core_client(app=None) -> TestClient:
    return TestClient(app or create_core_app())


def create_subscriptions_client() -> TestClient:
    return TestClient(create_subscriptions_app())


@pytest.fixture
def e2e_base_url() -> str:
    return os.getenv("E2E_BASE_URL", "http://127.0.0.1")


def wait_for_url(url: str, timeout_seconds: float = 30.0) -> httpx.Response:
    deadline = time.time() + timeout_seconds
    last_error: Exception | None = None

    while time.time() < deadline:
        try:
            response = httpx.get(url, timeout=5.0)
            if response.status_code == 200:
                return response
        except httpx.HTTPError as error:
            last_error = error
        time.sleep(1)

    pytest.skip(f"E2E environment is not ready for {url}. Last error: {last_error}")

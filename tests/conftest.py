import os
import time

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.engine import Engine, make_url
from sqlalchemy.orm import Session, sessionmaker

from apps.core_api.main import create_app as create_core_app
from apps.subscriptions_api.main import create_app as create_subscriptions_app
from packages.db import models  # noqa: F401
from packages.db.base import Base
from packages.db.session import create_engine_from_url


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


def _ensure_database_exists(database_url: str) -> None:
    url = make_url(database_url)
    admin_url = url.set(database="postgres")
    engine = create_engine_from_url(admin_url.render_as_string(hide_password=False))
    database_name = url.database

    with engine.connect() as connection:
        connection = connection.execution_options(isolation_level="AUTOCOMMIT")
        exists = connection.execute(
            text("SELECT 1 FROM pg_database WHERE datname = :database_name"),
            {"database_name": database_name},
        ).scalar()
        if not exists:
            connection.execute(text(f'CREATE DATABASE "{database_name}"'))

    engine.dispose()


@pytest.fixture(scope="session")
def test_database_url() -> str:
    return os.getenv(
        "TEST_DATABASE_URL",
        "postgresql+psycopg://balagan:change-me@127.0.0.1:55432/balagan_test",
    )


@pytest.fixture(scope="session")
def db_engine(test_database_url: str) -> Engine:
    _ensure_database_exists(test_database_url)
    engine = create_engine_from_url(test_database_url)
    yield engine
    engine.dispose()


@pytest.fixture
def db_session(db_engine: Engine) -> Session:
    Base.metadata.drop_all(db_engine)
    Base.metadata.create_all(db_engine)

    factory = sessionmaker(
        bind=db_engine,
        autoflush=False,
        autocommit=False,
        expire_on_commit=False,
    )
    session = factory()
    try:
        yield session
        session.commit()
    finally:
        session.close()

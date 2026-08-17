from __future__ import annotations

import base64

import pytest
from control_plane.crypto import ConfigCipher
from control_plane.database import Base, create_session_factory
from sqlalchemy import create_engine
from sqlalchemy.pool import StaticPool

TEST_FERNET_KEY = base64.urlsafe_b64encode(b"\x02" * 32).decode()


@pytest.fixture
def core_runtime():
    engine = create_engine(
        "sqlite+pysqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    factory = create_session_factory(engine)
    yield factory, ConfigCipher(TEST_FERNET_KEY)
    engine.dispose()

"""PostgreSQL-only checks for subscription-row serialization and backfill."""

from __future__ import annotations

import os
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest
from sqlalchemy import create_engine, delete, func, select
from sqlalchemy.orm import Session, sessionmaker

from control_plane.crypto import ConfigCipher
from control_plane.database import Base, create_session_factory
from control_plane.models import Subscription, SubscriptionDevice, UserAssignment
from control_plane.services import CoreService, token_hash

from .helpers import TEST_FERNET_KEY, capability_payload


@pytest.fixture
def postgres_factory():
    url = os.environ.get("BALAGAN_TEST_POSTGRES_URL")
    if not url:
        pytest.skip("requires a disposable PostgreSQL")
    engine = create_engine(url, pool_pre_ping=True)
    Base.metadata.create_all(engine)
    try:
        yield create_session_factory(engine)
    finally:
        Base.metadata.drop_all(engine)
        engine.dispose()


def _service(session: Session) -> CoreService:
    return CoreService(
        session,
        public_url="https://core.example",
        config_cipher=ConfigCipher(TEST_FERNET_KEY),
        device_hmac_key=b"h" * 32,
    )


def test_four_simultaneous_devices_admit_only_three(
    postgres_factory: sessionmaker[Session],
) -> None:
    with postgres_factory() as session:
        user, token = _service(session).create_user()
        user_id = user.id
    barrier = Barrier(4)

    def attempt(number: int) -> str:
        with postgres_factory() as session:
            barrier.wait(timeout=5)
            return _service(session).authorize_device(
                token_hash(token), f"device-{number}"
            )

    with ThreadPoolExecutor(max_workers=4) as executor:
        decisions = list(executor.map(attempt, range(4)))
    assert decisions.count("allowed") == 3
    assert decisions.count("device_limit_reached") == 1
    with postgres_factory() as session:
        subscription = session.get(Subscription, user_id)
        assert subscription is not None and subscription.device_blocked_at is None
        assert subscription.device_limit_exceeded_at is None
        assert session.scalar(
            select(func.count(SubscriptionDevice.id)).where(
                SubscriptionDevice.subscription_id == user_id
            )
        ) == 3


def test_repeated_capability_report_backfills_missing_assignment(
    postgres_factory: sessionmaker[Session],
) -> None:
    with postgres_factory() as session:
        core = _service(session)
        node = core.register_node("test-node")
        node_id = node.id
        core.update_capabilities(node_id, capability_payload("test-xhttp"))
        user, _ = core.create_user()
        user_id = user.id
        session.execute(
            delete(UserAssignment).where(UserAssignment.subscription_id == user_id)
        )
        session.commit()
        report = capability_payload("test-xhttp")
        report["sequence"] = 2
        core.update_capabilities(node_id, report)
        assert session.scalar(
            select(func.count(UserAssignment.id)).where(
                UserAssignment.subscription_id == user_id
            )
        ) == 1

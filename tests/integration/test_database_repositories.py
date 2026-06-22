from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy.exc import IntegrityError

from apps.core_api.repositories.audit_log_repository import AuditLogRepository
from apps.core_api.repositories.payment_repository import PaymentRepository
from apps.core_api.repositories.plan_repository import PlanRepository
from apps.core_api.repositories.user_repository import UserRepository
from apps.subscriptions_api.repositories.provisioning_job_repository import (
    ProvisioningJobRepository,
)
from apps.subscriptions_api.repositories.subscription_repository import SubscriptionRepository
from apps.subscriptions_api.repositories.subscription_token_repository import (
    SubscriptionTokenRepository,
)
from apps.subscriptions_api.repositories.vpn_client_repository import VpnClientRepository
from apps.subscriptions_api.repositories.vpn_node_repository import VpnNodeRepository
from packages.db.models import (
    PaymentStatus,
    ProvisioningJobStatus,
    SubscriptionStatus,
    SubscriptionTokenStatus,
    UserStatus,
    VpnClientStatus,
    VpnNodeStatus,
)


def _create_user(session):
    return UserRepository(session).create(
        telegram_id=1001,
        username="tester",
        first_name="Test",
        last_name="User",
        status=UserStatus.ACTIVE,
    )


def _create_plan(session):
    return PlanRepository(session).create(
        code="monthly",
        name="Monthly",
        duration_days=30,
        price_amount=999,
        currency="USD",
        is_active=True,
    )


def _create_subscription(session, user_id: int, plan_id: int):
    return SubscriptionRepository(session).create(
        user_id=user_id,
        plan_id=plan_id,
        status=SubscriptionStatus.PENDING,
        starts_at=datetime.now(UTC),
        expires_at=datetime.now(UTC) + timedelta(days=30),
    )


def test_creating_user(db_session) -> None:
    user = _create_user(db_session)

    assert user.id is not None
    assert user.telegram_id == 1001


def test_preventing_duplicate_telegram_id(db_session) -> None:
    _create_user(db_session)

    with pytest.raises(IntegrityError):
        UserRepository(db_session).create(
            telegram_id=1001,
            username="duplicate",
            first_name="Duplicate",
            last_name="User",
            status=UserStatus.ACTIVE,
        )
        db_session.flush()
    db_session.rollback()


def test_creating_plan(db_session) -> None:
    plan = _create_plan(db_session)

    assert plan.id is not None
    assert plan.code == "monthly"


def test_creating_payment_with_idempotency_key(db_session) -> None:
    user = _create_user(db_session)
    payment = PaymentRepository(db_session).create(
        user_id=user.id,
        provider="stub",
        provider_payment_id="payment-1",
        amount=999,
        currency="USD",
        status=PaymentStatus.PENDING,
        idempotency_key="idem-1",
    )

    assert payment.id is not None
    assert payment.idempotency_key == "idem-1"


def test_preventing_duplicate_payment_idempotency_key(db_session) -> None:
    user = _create_user(db_session)
    repository = PaymentRepository(db_session)
    repository.create(
        user_id=user.id,
        provider="stub",
        provider_payment_id="payment-1",
        amount=999,
        currency="USD",
        status=PaymentStatus.PENDING,
        idempotency_key="idem-1",
    )

    with pytest.raises(IntegrityError):
        repository.create(
            user_id=user.id,
            provider="stub",
            provider_payment_id="payment-2",
            amount=999,
            currency="USD",
            status=PaymentStatus.PENDING,
            idempotency_key="idem-1",
        )
        db_session.flush()
    db_session.rollback()


def test_creating_subscription(db_session) -> None:
    user = _create_user(db_session)
    plan = _create_plan(db_session)
    subscription = _create_subscription(db_session, user.id, plan.id)

    assert subscription.id is not None
    assert subscription.user_id == user.id


def test_creating_subscription_token_with_token_hash(db_session) -> None:
    user = _create_user(db_session)
    token = SubscriptionTokenRepository(db_session).create(
        user_id=user.id,
        token_hash="hash-1",
        status=SubscriptionTokenStatus.ACTIVE,
    )

    assert token.id is not None
    assert token.token_hash == "hash-1"


def test_preventing_duplicate_token_hash(db_session) -> None:
    user = _create_user(db_session)
    repository = SubscriptionTokenRepository(db_session)
    repository.create(
        user_id=user.id,
        token_hash="hash-1",
        status=SubscriptionTokenStatus.ACTIVE,
    )

    with pytest.raises(IntegrityError):
        repository.create(
            user_id=user.id,
            token_hash="hash-1",
            status=SubscriptionTokenStatus.ACTIVE,
        )
        db_session.flush()
    db_session.rollback()


def test_creating_vpn_node(db_session) -> None:
    node = VpnNodeRepository(db_session).create(
        code="node-1",
        name="Node 1",
        country="DE",
        api_url="https://node.example.invalid",
        status=VpnNodeStatus.ACTIVE,
        is_enabled=True,
    )

    assert node.id is not None
    assert node.code == "node-1"


def test_creating_vpn_client(db_session) -> None:
    user = _create_user(db_session)
    plan = _create_plan(db_session)
    subscription = _create_subscription(db_session, user.id, plan.id)
    node = VpnNodeRepository(db_session).create(
        code="node-1",
        name="Node 1",
        country="DE",
        api_url="https://node.example.invalid",
        status=VpnNodeStatus.ACTIVE,
        is_enabled=True,
    )
    client = VpnClientRepository(db_session).create(
        user_id=user.id,
        subscription_id=subscription.id,
        node_id=node.id,
        external_client_id="external-1",
        client_uuid="uuid-1",
        profile_name="profile-1",
        status=VpnClientStatus.ACTIVE,
    )

    assert client.id is not None
    assert client.client_uuid == "uuid-1"


def test_preventing_duplicate_client_for_same_user_subscription_node(db_session) -> None:
    user = _create_user(db_session)
    plan = _create_plan(db_session)
    subscription = _create_subscription(db_session, user.id, plan.id)
    node = VpnNodeRepository(db_session).create(
        code="node-1",
        name="Node 1",
        country="DE",
        api_url="https://node.example.invalid",
        status=VpnNodeStatus.ACTIVE,
        is_enabled=True,
    )
    repository = VpnClientRepository(db_session)
    repository.create(
        user_id=user.id,
        subscription_id=subscription.id,
        node_id=node.id,
        external_client_id="external-1",
        client_uuid="uuid-1",
        profile_name="profile-1",
        status=VpnClientStatus.ACTIVE,
    )

    with pytest.raises(IntegrityError):
        repository.create(
            user_id=user.id,
            subscription_id=subscription.id,
            node_id=node.id,
            external_client_id="external-2",
            client_uuid="uuid-2",
            profile_name="profile-2",
            status=VpnClientStatus.ACTIVE,
        )
        db_session.flush()
    db_session.rollback()


def test_creating_provisioning_job(db_session) -> None:
    user = _create_user(db_session)
    plan = _create_plan(db_session)
    subscription = _create_subscription(db_session, user.id, plan.id)
    node = VpnNodeRepository(db_session).create(
        code="node-1",
        name="Node 1",
        country="DE",
        api_url="https://node.example.invalid",
        status=VpnNodeStatus.ACTIVE,
        is_enabled=True,
    )
    job = ProvisioningJobRepository(db_session).create(
        job_type="create-client",
        status=ProvisioningJobStatus.PENDING,
        user_id=user.id,
        subscription_id=subscription.id,
        node_id=node.id,
        payload={"client_uuid": "uuid-1"},
        attempts=0,
        max_attempts=5,
    )

    assert job.id is not None
    assert job.job_type == "create-client"


def test_creating_audit_log(db_session) -> None:
    audit_log = AuditLogRepository(db_session).create(
        actor_type="system",
        actor_id="scheduler",
        action="created",
        entity_type="provisioning_job",
        entity_id="1",
        metadata_json={"source": "test"},
    )

    assert audit_log.id is not None
    assert audit_log.metadata_json == {"source": "test"}

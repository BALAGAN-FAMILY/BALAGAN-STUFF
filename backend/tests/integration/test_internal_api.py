"""
Интеграционные тесты для Internal API (Provisioner + Sub Hub).
"""
from datetime import datetime, timedelta, timezone

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings, get_settings
from app.db.models import VpnClient, VpnNode
from app.db.repositories.vpn_client_repo import VpnClientRepository
from app.db.repositories.vpn_node_repo import VpnNodeRepository
from app.db.session import get_session
from app.domain.enums import JobOperation, JobStatus
from app.main import create_app
from app.services.provisioning_service import ProvisioningService
from app.services.subscription_service import SubscriptionService
from app.services.token_service import TokenService
from app.services.user_service import UserService
from app.services.plan_service import PlanService


def _settings() -> Settings:
    return Settings(
        robokassa_merchant_login="balagan-test",
        robokassa_password1="password-1",
        robokassa_password2="password-2",
        robokassa_test_mode=True,
    )


async def _make_node(session: AsyncSession, name: str) -> VpnNode:
    node = VpnNode(
        name=name,
        display_name=name,
        host="vpn.internal.test",
        xray_port=443,
        panel_url="http://vpn.internal.test:54321",
        panel_inbound_id=1,
        reality_pbk="test_pbk",
        reality_sid="test_sid",
    )
    return await VpnNodeRepository(session).save(node)


@pytest.fixture
async def api_client(db_session: AsyncSession):
    app = create_app()
    settings = _settings()

    async def override_session():
        yield db_session

    app.dependency_overrides[get_session] = override_session
    app.dependency_overrides[get_settings] = lambda: settings

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        yield client

    app.dependency_overrides.clear()


# ---------------------------------------------------------------------------
# Jobs: list pending
# ---------------------------------------------------------------------------

async def test_internal_list_pending_jobs_empty(api_client: AsyncClient) -> None:
    response = await api_client.get("/internal/v1/jobs/pending")
    assert response.status_code == 200
    assert response.json() == []


async def test_internal_list_pending_jobs_returns_job_with_node(
    api_client: AsyncClient,
    db_session: AsyncSession,
) -> None:
    from app.db.repositories.provisioning_repo import ProvisioningRepository

    user = await UserService(db_session).upsert(980001, None, None)
    node = await _make_node(db_session, "internal-node-pending")
    expires_at = datetime.now(tz=timezone.utc) + timedelta(days=30)
    jobs = await ProvisioningService(db_session).schedule_all_nodes(user.id, expires_at)
    assert len(jobs) == 1

    # Верифицируем, что list_pending видит задачу напрямую через репозиторий
    direct = await ProvisioningRepository(db_session).list_pending()
    assert len(direct) == 1, f"list_pending вернул {len(direct)} задач (ожидалось 1)"

    response = await api_client.get("/internal/v1/jobs/pending")
    assert response.status_code == 200
    body = response.json()
    assert len(body) == 1, f"API вернул {len(body)} задач (ожидалось 1)"
    assert body[0]["job"]["id"] == str(jobs[0].id)
    assert body[0]["job"]["operation"] == JobOperation.CREATE.value
    assert body[0]["node"]["id"] == str(node.id)
    assert body[0]["node"]["panel_url"] == "http://vpn.internal.test:54321"
    assert body[0]["node"]["panel_inbound_id"] == 1


# ---------------------------------------------------------------------------
# Jobs: update status
# ---------------------------------------------------------------------------

async def test_internal_update_job_to_in_progress(
    api_client: AsyncClient,
    db_session: AsyncSession,
) -> None:
    user = await UserService(db_session).upsert(980002, None, None)
    await _make_node(db_session, "internal-node-inprogress")
    jobs = await ProvisioningService(db_session).schedule_all_nodes(
        user.id, datetime.now(tz=timezone.utc) + timedelta(days=30)
    )
    job_id = str(jobs[0].id)

    response = await api_client.patch(
        f"/internal/v1/jobs/{job_id}",
        json={"status": "in_progress"},
    )
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == JobStatus.IN_PROGRESS.value
    assert body["attempts"] == 1
    assert body["started_at"] is not None


async def test_internal_update_job_to_completed(
    api_client: AsyncClient,
    db_session: AsyncSession,
) -> None:
    user = await UserService(db_session).upsert(980003, None, None)
    await _make_node(db_session, "internal-node-completed")
    jobs = await ProvisioningService(db_session).schedule_all_nodes(
        user.id, datetime.now(tz=timezone.utc) + timedelta(days=30)
    )
    job_id = str(jobs[0].id)

    await api_client.patch(f"/internal/v1/jobs/{job_id}", json={"status": "in_progress"})
    response = await api_client.patch(f"/internal/v1/jobs/{job_id}", json={"status": "completed"})
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == JobStatus.COMPLETED.value
    assert body["completed_at"] is not None


async def test_internal_update_job_failed_reschedules_if_retries_remain(
    api_client: AsyncClient,
    db_session: AsyncSession,
) -> None:
    user = await UserService(db_session).upsert(980004, None, None)
    await _make_node(db_session, "internal-node-failed")
    jobs = await ProvisioningService(db_session).schedule_all_nodes(
        user.id, datetime.now(tz=timezone.utc) + timedelta(days=30)
    )
    job_id = str(jobs[0].id)

    await api_client.patch(f"/internal/v1/jobs/{job_id}", json={"status": "in_progress"})
    response = await api_client.patch(
        f"/internal/v1/jobs/{job_id}",
        json={"status": "failed", "error_message": "xray connection refused"},
    )
    assert response.status_code == 200
    body = response.json()
    # attempts=1 < max_attempts=3 → reschedule
    assert body["status"] == JobStatus.PENDING.value
    assert body["error_message"] == "xray connection refused"


async def test_internal_update_job_not_found(api_client: AsyncClient) -> None:
    import uuid
    response = await api_client.patch(
        f"/internal/v1/jobs/{uuid.uuid4()}",
        json={"status": "completed"},
    )
    assert response.status_code == 404
    assert response.json()["error"]["code"] == "job_not_found"


# ---------------------------------------------------------------------------
# VpnClients
# ---------------------------------------------------------------------------

async def test_internal_register_vpn_client(
    api_client: AsyncClient,
    db_session: AsyncSession,
) -> None:
    user = await UserService(db_session).upsert(980005, None, None)
    node = await _make_node(db_session, "internal-node-reg-client")

    response = await api_client.post(
        "/internal/v1/vpn-clients",
        json={
            "user_id": str(user.id),
            "node_id": str(node.id),
            "xray_uuid": "new-xray-uuid-001",
            "xray_email": f"{user.id}@balagan.vpn",
            "is_enabled": True,
        },
    )
    assert response.status_code == 201
    body = response.json()
    assert body["xray_uuid"] == "new-xray-uuid-001"
    assert body["user_id"] == str(user.id)
    assert body["node_id"] == str(node.id)


async def test_internal_register_vpn_client_updates_existing(
    api_client: AsyncClient,
    db_session: AsyncSession,
) -> None:
    user = await UserService(db_session).upsert(980006, None, None)
    node = await _make_node(db_session, "internal-node-reg-update")
    existing = await VpnClientRepository(db_session).save(
        VpnClient(
            user_id=user.id,
            node_id=node.id,
            xray_uuid="old-uuid",
            xray_email=f"{user.id}@balagan.vpn",
        )
    )

    response = await api_client.post(
        "/internal/v1/vpn-clients",
        json={
            "user_id": str(user.id),
            "node_id": str(node.id),
            "xray_uuid": "rotated-uuid",
            "xray_email": f"{user.id}@balagan.vpn",
        },
    )
    assert response.status_code == 201
    body = response.json()
    assert body["id"] == str(existing.id)
    assert body["xray_uuid"] == "rotated-uuid"


async def test_internal_update_vpn_client_xray_uuid(
    api_client: AsyncClient,
    db_session: AsyncSession,
) -> None:
    user = await UserService(db_session).upsert(980007, None, None)
    node = await _make_node(db_session, "internal-node-patch-client")
    client = await VpnClientRepository(db_session).save(
        VpnClient(
            user_id=user.id,
            node_id=node.id,
            xray_uuid="before-rotation",
            xray_email=f"{user.id}@balagan.vpn",
        )
    )

    response = await api_client.patch(
        f"/internal/v1/vpn-clients/{client.id}",
        json={"xray_uuid": "after-rotation"},
    )
    assert response.status_code == 200
    assert response.json()["xray_uuid"] == "after-rotation"


async def test_internal_update_vpn_client_not_found(api_client: AsyncClient) -> None:
    import uuid
    response = await api_client.patch(
        f"/internal/v1/vpn-clients/{uuid.uuid4()}",
        json={"is_enabled": False},
    )
    assert response.status_code == 404
    assert response.json()["error"]["code"] == "vpn_client_not_found"


# ---------------------------------------------------------------------------
# Active VPN clients list
# ---------------------------------------------------------------------------

async def test_internal_list_active_clients_empty(api_client: AsyncClient) -> None:
    response = await api_client.get("/internal/v1/vpn-clients/active")
    assert response.status_code == 200
    assert response.json() == []


# ---------------------------------------------------------------------------
# Subscription bundle (Sub Hub)
# ---------------------------------------------------------------------------

async def test_internal_subscription_bundle_returns_bundle(
    api_client: AsyncClient,
    db_session: AsyncSession,
) -> None:
    user = await UserService(db_session).upsert(980008, None, None)
    plan = await PlanService(db_session).get_by_code("m1")
    await SubscriptionService(db_session).activate_or_extend(user.id, plan)
    node = await _make_node(db_session, "internal-node-bundle")
    await VpnClientRepository(db_session).save(
        VpnClient(
            user_id=user.id,
            node_id=node.id,
            xray_uuid="bundle-uuid",
            xray_email=f"{user.id}@balagan.vpn",
            is_enabled=True,
        )
    )
    token = await TokenService(db_session).get_or_create(user.id)

    response = await api_client.get(f"/internal/v1/subscription-bundle/{token.token}")
    assert response.status_code == 200
    body = response.json()
    assert body["user_id"] == str(user.id)
    assert len(body["nodes"]) == 1
    assert body["nodes"][0]["xray_uuid"] == "bundle-uuid"


async def test_internal_subscription_bundle_404_for_invalid_token(
    api_client: AsyncClient,
) -> None:
    response = await api_client.get("/internal/v1/subscription-bundle/nonexistent-token")
    assert response.status_code == 404
    assert response.json()["error"]["code"] == "user_not_found"

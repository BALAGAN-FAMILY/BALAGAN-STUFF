import uuid
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import ProvisioningJob, VpnNode
from app.db.repositories.provisioning_repo import ProvisioningRepository
from app.db.repositories.user_repo import UserRepository
from app.db.repositories.vpn_node_repo import VpnNodeRepository
from app.domain.enums import JobOperation, JobStatus


async def _make_node(session: AsyncSession, name: str) -> VpnNode:
    node = VpnNode(
        name=name,
        display_name=name,
        host="1.2.3.4",
        xray_port=443,
        panel_url="http://1.2.3.4:54321",
        panel_inbound_id=1,
        reality_pbk="test_pbk",
        reality_sid="test_sid",
    )
    return await VpnNodeRepository(session).save(node)


async def _make_job(
    session: AsyncSession,
    user_id: uuid.UUID,
    node_id: uuid.UUID,
    status: JobStatus = JobStatus.PENDING,
    started_at: datetime | None = None,
    scheduled_at: datetime | None = None,
) -> ProvisioningJob:
    job = ProvisioningJob(
        user_id=user_id,
        node_id=node_id,
        operation=JobOperation.CREATE,
        status=status,
        started_at=started_at,
        scheduled_at=scheduled_at or datetime.now(tz=timezone.utc),
    )
    return await ProvisioningRepository(session).save(job)


async def test_list_pending_returns_pending_jobs(db_session: AsyncSession) -> None:
    user = await UserRepository(db_session).upsert(400001, None, None)
    node = await _make_node(db_session, "node-pend-test")
    job = await _make_job(db_session, user.id, node.id)
    repo = ProvisioningRepository(db_session)
    pending = await repo.list_pending()
    ids = [j.id for j in pending]
    assert job.id in ids


async def test_list_pending_excludes_completed(db_session: AsyncSession) -> None:
    user = await UserRepository(db_session).upsert(400002, None, None)
    node = await _make_node(db_session, "node-comp-test")
    job = await _make_job(db_session, user.id, node.id, status=JobStatus.COMPLETED)
    repo = ProvisioningRepository(db_session)
    pending = await repo.list_pending()
    ids = [j.id for j in pending]
    assert job.id not in ids


async def test_list_pending_respects_scheduled_at(db_session: AsyncSession) -> None:
    user = await UserRepository(db_session).upsert(400003, None, None)
    node = await _make_node(db_session, "node-sched-test")
    future = datetime.now(tz=timezone.utc) + timedelta(hours=1)
    job = await _make_job(db_session, user.id, node.id, scheduled_at=future)
    repo = ProvisioningRepository(db_session)
    pending = await repo.list_pending()
    ids = [j.id for j in pending]
    assert job.id not in ids


async def test_list_stale_returns_old_in_progress(db_session: AsyncSession) -> None:
    user = await UserRepository(db_session).upsert(400004, None, None)
    node = await _make_node(db_session, "node-stale-test")
    old_start = datetime.now(tz=timezone.utc) - timedelta(minutes=15)
    job = await _make_job(
        db_session, user.id, node.id,
        status=JobStatus.IN_PROGRESS,
        started_at=old_start,
    )
    repo = ProvisioningRepository(db_session)
    stale = await repo.list_stale(stale_minutes=10)
    ids = [j.id for j in stale]
    assert job.id in ids


async def test_list_stale_excludes_recent_in_progress(db_session: AsyncSession) -> None:
    user = await UserRepository(db_session).upsert(400005, None, None)
    node = await _make_node(db_session, "node-fresh-test")
    recent_start = datetime.now(tz=timezone.utc) - timedelta(minutes=2)
    job = await _make_job(
        db_session, user.id, node.id,
        status=JobStatus.IN_PROGRESS,
        started_at=recent_start,
    )
    repo = ProvisioningRepository(db_session)
    stale = await repo.list_stale(stale_minutes=10)
    ids = [j.id for j in stale]
    assert job.id not in ids


async def test_count_pending_for_user_node(db_session: AsyncSession) -> None:
    user = await UserRepository(db_session).upsert(400006, None, None)
    node = await _make_node(db_session, "node-count-test")
    await _make_job(db_session, user.id, node.id)
    await _make_job(db_session, user.id, node.id)
    repo = ProvisioningRepository(db_session)
    count = await repo.count_pending_for_user_node(
        user.id, node.id, JobOperation.CREATE
    )
    assert count == 2

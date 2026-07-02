"""Unit-тесты reconciler: reconcile_node + логика ветвлений."""
import uuid
from datetime import datetime, timezone
from unittest.mock import AsyncMock

import pytest

from app.backend_client import NodeData, VpnClientData
from app.reconciler import reconcile_node
from app.xray_client.models import XrayClientInfo

_NODE_ID = uuid.uuid4()
_USER_ID = uuid.uuid4()
_CLIENT_ID = uuid.uuid4()
_EXPIRES_AT = datetime(2026, 12, 1, tzinfo=timezone.utc)
_EMAIL = f"{_USER_ID}@balagan.vpn"
_EXPIRY_MS = int(_EXPIRES_AT.timestamp() * 1000)


@pytest.fixture
def node() -> NodeData:
    return NodeData(
        id=_NODE_ID,
        name="rec-node",
        display_name="Reconcile Node",
        panel_url="http://panel.test",
        panel_inbound_id=1,
        limit_ip=2,
        host="1.2.3.4",
        xray_port=443,
        reality_pbk="pbk",
        reality_sid="sid",
        reality_sni="sni",
        reality_fp="chrome",
        flow="xtls-rprx-vision",
    )


@pytest.fixture
def expected_client() -> VpnClientData:
    return VpnClientData(
        id=_CLIENT_ID,
        user_id=_USER_ID,
        node_id=_NODE_ID,
        xray_uuid="backend-uuid",
        xray_email=_EMAIL,
        is_enabled=True,
        expires_at=_EXPIRES_AT,
        last_synced_at=None,
    )


@pytest.fixture
def actual_client() -> XrayClientInfo:
    return XrayClientInfo(
        xray_uuid="backend-uuid",
        email=_EMAIL,
        enabled=True,
        expiry_time_ms=_EXPIRY_MS,
    )


def _make_xray(clients: list[XrayClientInfo]) -> AsyncMock:
    xray = AsyncMock()
    xray.list_clients = AsyncMock(return_value=clients)
    return xray


def _make_backend() -> AsyncMock:
    backend = AsyncMock()
    backend.create_job = AsyncMock(return_value=None)
    backend.update_vpn_client = AsyncMock(return_value=None)
    return backend


async def test_no_diff_no_jobs(node, expected_client, actual_client):
    backend = _make_backend()
    xray = _make_xray([actual_client])
    stats = await reconcile_node(node, [expected_client], backend, xray)
    backend.create_job.assert_not_awaited()
    backend.update_vpn_client.assert_not_awaited()
    assert stats == {"created": 0, "disabled": 0, "updated": 0, "uuid_synced": 0}


async def test_missing_on_node_schedules_create(node, expected_client):
    backend = _make_backend()
    xray = _make_xray([])  # actual is empty
    stats = await reconcile_node(node, [expected_client], backend, xray)
    backend.create_job.assert_awaited_once()
    call_kwargs = backend.create_job.call_args.kwargs
    assert call_kwargs["operation"] == "create"
    assert call_kwargs["user_id"] == _USER_ID
    assert stats["created"] == 1


async def test_extra_on_node_schedules_disable(node):
    extra = XrayClientInfo(
        xray_uuid="extra-uuid",
        email=f"{_USER_ID}@balagan.vpn",
        enabled=True,
        expiry_time_ms=0,
    )
    backend = _make_backend()
    xray = _make_xray([extra])
    # expected is empty — extra client should be disabled
    stats = await reconcile_node(node, [], backend, xray)
    backend.create_job.assert_awaited_once()
    call_kwargs = backend.create_job.call_args.kwargs
    assert call_kwargs["operation"] == "disable"
    assert stats["disabled"] == 1


async def test_expiry_drift_schedules_update_expiry(node, expected_client):
    from datetime import timedelta
    actual = XrayClientInfo(
        xray_uuid="backend-uuid",
        email=_EMAIL,
        enabled=True,
        expiry_time_ms=int((_EXPIRES_AT + timedelta(hours=2)).timestamp() * 1000),
    )
    backend = _make_backend()
    xray = _make_xray([actual])
    stats = await reconcile_node(node, [expected_client], backend, xray)
    backend.create_job.assert_awaited_once()
    call_kwargs = backend.create_job.call_args.kwargs
    assert call_kwargs["operation"] == "update_expiry"
    assert stats["updated"] == 1


async def test_uuid_mismatch_syncs_directly(node, expected_client):
    actual = XrayClientInfo(
        xray_uuid="new-uuid-from-xray",  # rotated
        email=_EMAIL,
        enabled=True,
        expiry_time_ms=_EXPIRY_MS,
    )
    backend = _make_backend()
    xray = _make_xray([actual])
    stats = await reconcile_node(node, [expected_client], backend, xray)
    backend.create_job.assert_not_awaited()
    backend.update_vpn_client.assert_awaited_once()
    upd_kwargs = backend.update_vpn_client.call_args.kwargs
    assert upd_kwargs["xray_uuid"] == "new-uuid-from-xray"
    assert upd_kwargs["client_id"] == _CLIENT_ID
    assert stats["uuid_synced"] == 1


async def test_xray_unreachable_returns_empty_stats(node, expected_client):
    from app.xray_client.exceptions import XrayNetworkError
    xray = AsyncMock()
    xray.list_clients = AsyncMock(side_effect=XrayNetworkError("timeout"))
    backend = _make_backend()
    stats = await reconcile_node(node, [expected_client], backend, xray)
    backend.create_job.assert_not_awaited()
    assert stats == {"created": 0, "disabled": 0, "updated": 0, "uuid_synced": 0}


async def test_extra_client_with_invalid_email_is_skipped(node):
    extra = XrayClientInfo(
        xray_uuid="extra-uuid",
        email="not-a-uuid@balagan.vpn",
        enabled=True,
        expiry_time_ms=0,
    )
    backend = _make_backend()
    xray = _make_xray([extra])
    stats = await reconcile_node(node, [], backend, xray)
    # Invalid email (not parseable as UUID) → skip
    backend.create_job.assert_not_awaited()
    assert stats["disabled"] == 0

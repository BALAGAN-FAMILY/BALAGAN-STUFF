"""Общие фикстуры для unit-тестов Provisioner."""
import uuid
from datetime import datetime, timezone
from unittest.mock import AsyncMock

import pytest

from app.backend_client import JobData, JobWithNodeData, NodeData, VpnClientData
from app.xray_client.models import XrayClientInfo

_NODE_ID = uuid.uuid4()
_USER_ID = uuid.uuid4()
_JOB_ID = uuid.uuid4()
_CLIENT_ID = uuid.uuid4()
_EXPIRES_AT = datetime(2026, 12, 1, tzinfo=timezone.utc)


@pytest.fixture
def node() -> NodeData:
    return NodeData(
        id=_NODE_ID,
        name="test-node",
        display_name="Test Node",
        panel_url="http://panel.test:54321",
        panel_inbound_id=1,
        limit_ip=2,
        host="1.2.3.4",
        xray_port=443,
        reality_pbk="test_pbk",
        reality_sid="test_sid",
        reality_sni="microsoft.com",
        reality_fp="chrome",
        flow="xtls-rprx-vision",
    )


@pytest.fixture
def make_job(node):
    def _factory(operation: str, payload: dict | None = None) -> JobWithNodeData:
        p = payload or {
            "xray_email": f"{_USER_ID}@balagan.vpn",
            "expires_at": _EXPIRES_AT.isoformat(),
            "vpn_client_id": str(_CLIENT_ID),
        }
        return JobWithNodeData(
            job=JobData(
                id=_JOB_ID,
                user_id=_USER_ID,
                node_id=_NODE_ID,
                operation=operation,
                payload=p,
                status="pending",
                attempts=0,
                max_attempts=3,
            ),
            node=node,
        )
    return _factory


@pytest.fixture
def mock_backend() -> AsyncMock:
    backend = AsyncMock()
    backend.mark_in_progress = AsyncMock(return_value=None)
    backend.mark_completed = AsyncMock(return_value=None)
    backend.mark_failed = AsyncMock(return_value=None)
    backend.register_vpn_client = AsyncMock(return_value=None)
    backend.update_vpn_client = AsyncMock(return_value=None)
    backend.create_job = AsyncMock(return_value=None)
    return backend


@pytest.fixture
def mock_xray() -> AsyncMock:
    xray = AsyncMock()
    xray.add_client = AsyncMock(return_value="new-uuid-001")
    xray.update_client = AsyncMock(return_value="rotated-uuid-001")
    xray.delete_client = AsyncMock(return_value=None)
    xray.get_client = AsyncMock(return_value=XrayClientInfo(
        xray_uuid="existing-uuid",
        email=f"{_USER_ID}@balagan.vpn",
        enabled=True,
        expiry_time_ms=int(_EXPIRES_AT.timestamp() * 1000),
        limit_ip=2,
    ))
    xray.list_clients = AsyncMock(return_value=[])
    return xray


@pytest.fixture
def vpn_client_data() -> VpnClientData:
    return VpnClientData(
        id=_CLIENT_ID,
        user_id=_USER_ID,
        node_id=_NODE_ID,
        xray_uuid="existing-uuid",
        xray_email=f"{_USER_ID}@balagan.vpn",
        is_enabled=True,
        expires_at=_EXPIRES_AT,
        last_synced_at=None,
    )

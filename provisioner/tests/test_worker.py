"""Unit-тесты worker: process_job для каждой операции."""
import uuid
from unittest.mock import AsyncMock, patch

import pytest

from app.worker import process_job


async def _run_job(make_job, mock_backend, mock_xray, operation, payload=None):
    job_with_node = make_job(operation, payload)
    xray_clients = {}
    with patch("app.worker.XrayClient", return_value=mock_xray):
        await process_job(job_with_node, mock_backend, xray_clients, "admin", "secret")
    return job_with_node


async def test_process_create_marks_in_progress_and_completed(make_job, mock_backend, mock_xray):
    job_with_node = await _run_job(
        make_job, mock_backend, mock_xray, "create",
        payload={"xray_email": "user@balagan.vpn", "expires_at": "2026-12-01T00:00:00+00:00"},
    )
    mock_backend.mark_in_progress.assert_awaited_once_with(job_with_node.job.id)
    mock_backend.mark_completed.assert_awaited_once_with(job_with_node.job.id)
    mock_backend.mark_failed.assert_not_awaited()


async def test_process_create_calls_add_client_and_registers(make_job, mock_backend, mock_xray):
    await _run_job(
        make_job, mock_backend, mock_xray, "create",
        payload={"xray_email": "user@balagan.vpn", "expires_at": "2026-12-01T00:00:00+00:00"},
    )
    mock_xray.add_client.assert_awaited_once()
    call_kwargs = mock_xray.add_client.call_args
    assert call_kwargs.kwargs["email"] == "user@balagan.vpn"
    assert call_kwargs.kwargs["limit_ip"] == 2

    mock_backend.register_vpn_client.assert_awaited_once()
    reg_kwargs = mock_backend.register_vpn_client.call_args.kwargs
    assert reg_kwargs["xray_uuid"] == "new-uuid-001"
    assert reg_kwargs["xray_email"] == "user@balagan.vpn"


async def test_process_update_expiry_updates_uuid_and_expires(make_job, mock_backend, mock_xray):
    client_id = uuid.uuid4()
    await _run_job(
        make_job, mock_backend, mock_xray, "update_expiry",
        payload={
            "xray_email": "user@balagan.vpn",
            "expires_at": "2026-12-01T00:00:00+00:00",
            "vpn_client_id": str(client_id),
        },
    )
    mock_xray.update_client.assert_awaited_once()
    mock_backend.update_vpn_client.assert_awaited_once()
    upd_kwargs = mock_backend.update_vpn_client.call_args.kwargs
    assert upd_kwargs["xray_uuid"] == "rotated-uuid-001"
    assert upd_kwargs["client_id"] == client_id


async def test_process_enable_sets_enabled_true(make_job, mock_backend, mock_xray):
    client_id = uuid.uuid4()
    await _run_job(
        make_job, mock_backend, mock_xray, "enable",
        payload={"xray_email": "user@balagan.vpn", "vpn_client_id": str(client_id)},
    )
    call_kwargs = mock_xray.update_client.call_args.kwargs
    assert call_kwargs["enabled"] is True
    upd_kwargs = mock_backend.update_vpn_client.call_args.kwargs
    assert upd_kwargs["is_enabled"] is True


async def test_process_disable_sets_enabled_false(make_job, mock_backend, mock_xray):
    client_id = uuid.uuid4()
    await _run_job(
        make_job, mock_backend, mock_xray, "disable",
        payload={"xray_email": "user@balagan.vpn", "vpn_client_id": str(client_id)},
    )
    call_kwargs = mock_xray.update_client.call_args.kwargs
    assert call_kwargs["enabled"] is False
    upd_kwargs = mock_backend.update_vpn_client.call_args.kwargs
    assert upd_kwargs["is_enabled"] is False


async def test_process_delete_calls_delete_client(make_job, mock_backend, mock_xray):
    await _run_job(
        make_job, mock_backend, mock_xray, "delete",
        payload={"xray_email": "user@balagan.vpn"},
    )
    mock_xray.delete_client.assert_awaited_once()
    mock_backend.update_vpn_client.assert_not_awaited()
    mock_backend.mark_completed.assert_awaited_once()


async def test_process_sync_updates_uuid_from_xray(make_job, mock_backend, mock_xray):
    from app.xray_client.models import XrayClientInfo
    from datetime import datetime, timezone
    client_id = uuid.uuid4()
    mock_xray.get_client = AsyncMock(return_value=XrayClientInfo(
        xray_uuid="synced-uuid-from-xray",
        email="user@balagan.vpn",
        enabled=True,
        expiry_time_ms=0,
    ))
    await _run_job(
        make_job, mock_backend, mock_xray, "sync",
        payload={"xray_email": "user@balagan.vpn", "vpn_client_id": str(client_id)},
    )
    upd_kwargs = mock_backend.update_vpn_client.call_args.kwargs
    assert upd_kwargs["xray_uuid"] == "synced-uuid-from-xray"
    assert upd_kwargs["client_id"] == client_id


async def test_process_job_marks_failed_on_xray_error(make_job, mock_backend, mock_xray):
    from app.xray_client.exceptions import XrayNetworkError
    mock_xray.add_client = AsyncMock(side_effect=XrayNetworkError("connection refused"))
    job_with_node = await _run_job(
        make_job, mock_backend, mock_xray, "create",
        payload={"xray_email": "user@balagan.vpn", "expires_at": None},
    )
    mock_backend.mark_failed.assert_awaited_once()
    error_arg = mock_backend.mark_failed.call_args[0][1]
    assert "XrayNetworkError" in error_arg
    mock_backend.mark_completed.assert_not_awaited()


async def test_process_disable_without_vpn_client_id_skips_backend_update(make_job, mock_backend, mock_xray):
    await _run_job(
        make_job, mock_backend, mock_xray, "disable",
        payload={"xray_email": "user@balagan.vpn"},  # no vpn_client_id
    )
    mock_xray.update_client.assert_awaited_once()
    mock_backend.update_vpn_client.assert_not_awaited()
    mock_backend.mark_completed.assert_awaited_once()

"""
Worker: каждые N секунд забирает pending-задачи и выполняет их на VPN-нодах.

Обработка задач:
  create        → add_client на 3x-ui → register_vpn_client на Backend
  update_expiry → update_client → update_vpn_client (xray_uuid + expires_at)
  enable        → update_client(enabled=True) → update_vpn_client
  disable       → update_client(enabled=False) → update_vpn_client
  delete        → delete_client (запись в Backend не удаляем)
  sync          → get_client → update_vpn_client если UUID расхожится

Ошибки изолированы по задачам (asyncio.gather return_exceptions=True).
Retry-логику реализует Backend: при status=failed он решает reschedule/fail.
"""
import asyncio
import logging
from datetime import datetime, timezone

from app.backend_client import BackendClient, JobWithNodeData
from app.xray_client import XrayClient, XrayClientNotFoundError

logger = logging.getLogger(__name__)


def _parse_expires(payload: dict) -> datetime | None:
    raw = payload.get("expires_at")
    if not raw:
        return None
    return datetime.fromisoformat(raw)


def _now() -> datetime:
    return datetime.now(tz=timezone.utc)


async def _process_create(job_with_node: JobWithNodeData, backend: BackendClient, xray: XrayClient) -> None:
    job, node = job_with_node.job, job_with_node.node
    expires_at = _parse_expires(job.payload)
    xray_email = job.payload["xray_email"]

    xray_uuid = await xray.add_client(
        inbound_id=node.panel_inbound_id,
        email=xray_email,
        limit_ip=node.limit_ip,
        expires_at=expires_at,
    )
    await backend.register_vpn_client(
        user_id=job.user_id,
        node_id=job.node_id,
        xray_uuid=xray_uuid,
        xray_email=xray_email,
        is_enabled=True,
        expires_at=expires_at,
    )


async def _process_update_expiry(job_with_node: JobWithNodeData, backend: BackendClient, xray: XrayClient) -> None:
    job, node = job_with_node.job, job_with_node.node
    expires_at = _parse_expires(job.payload)
    xray_email = job.payload["xray_email"]
    vpn_client_id = job.payload.get("vpn_client_id")

    new_uuid = await xray.update_client(
        inbound_id=node.panel_inbound_id,
        email=xray_email,
        expires_at=expires_at,
    )
    if vpn_client_id:
        import uuid
        await backend.update_vpn_client(
            client_id=uuid.UUID(vpn_client_id),
            xray_uuid=new_uuid,
            expires_at=expires_at,
            last_synced_at=_now(),
        )


async def _process_enable(job_with_node: JobWithNodeData, backend: BackendClient, xray: XrayClient) -> None:
    job, node = job_with_node.job, job_with_node.node
    xray_email = job.payload["xray_email"]
    vpn_client_id = job.payload.get("vpn_client_id")

    new_uuid = await xray.update_client(
        inbound_id=node.panel_inbound_id,
        email=xray_email,
        enabled=True,
    )
    if vpn_client_id:
        import uuid
        await backend.update_vpn_client(
            client_id=uuid.UUID(vpn_client_id),
            xray_uuid=new_uuid,
            is_enabled=True,
            last_synced_at=_now(),
        )


async def _process_disable(job_with_node: JobWithNodeData, backend: BackendClient, xray: XrayClient) -> None:
    job, node = job_with_node.job, job_with_node.node
    xray_email = job.payload["xray_email"]
    vpn_client_id = job.payload.get("vpn_client_id")

    await xray.update_client(
        inbound_id=node.panel_inbound_id,
        email=xray_email,
        enabled=False,
    )
    if vpn_client_id:
        import uuid
        await backend.update_vpn_client(
            client_id=uuid.UUID(vpn_client_id),
            is_enabled=False,
            last_synced_at=_now(),
        )


async def _process_delete(job_with_node: JobWithNodeData, backend: BackendClient, xray: XrayClient) -> None:
    job, node = job_with_node.job, job_with_node.node
    await xray.delete_client(
        inbound_id=node.panel_inbound_id,
        email=job.payload["xray_email"],
    )


async def _process_sync(job_with_node: JobWithNodeData, backend: BackendClient, xray: XrayClient) -> None:
    job, node = job_with_node.job, job_with_node.node
    xray_email = job.payload["xray_email"]
    vpn_client_id = job.payload.get("vpn_client_id")

    client_info = await xray.get_client(node.panel_inbound_id, xray_email)
    if client_info is None:
        raise XrayClientNotFoundError(f"sync: client {xray_email} not found on node {node.id}")

    if vpn_client_id:
        import uuid
        await backend.update_vpn_client(
            client_id=uuid.UUID(vpn_client_id),
            xray_uuid=client_info.xray_uuid,
            last_synced_at=_now(),
        )


_HANDLERS = {
    "create": _process_create,
    "update_expiry": _process_update_expiry,
    "enable": _process_enable,
    "disable": _process_disable,
    "delete": _process_delete,
    "sync": _process_sync,
}


async def process_job(
    job_with_node: JobWithNodeData,
    backend: BackendClient,
    xray_clients: dict,  # node_id → XrayClient
    panel_username: str,
    panel_password: str,
) -> None:
    job = job_with_node.job
    node = job_with_node.node

    node_key = str(node.id)
    if node_key not in xray_clients:
        xray_clients[node_key] = XrayClient(node.panel_url, panel_username, panel_password)
    xray = xray_clients[node_key]

    await backend.mark_in_progress(job.id)
    logger.info("Processing job %s op=%s node=%s", job.id, job.operation, node.name)

    try:
        handler = _HANDLERS.get(job.operation)
        if handler is None:
            raise ValueError(f"Unknown operation: {job.operation}")
        await handler(job_with_node, backend, xray)
        await backend.mark_completed(job.id)
        logger.info("Job %s completed", job.id)
    except Exception as exc:
        error_msg = f"{type(exc).__name__}: {exc}"
        logger.error("Job %s failed: %s", job.id, error_msg)
        await backend.mark_failed(job.id, error_msg)


async def run_worker(backend: BackendClient, panel_username: str, panel_password: str, poll_interval: int) -> None:
    logger.info("Worker started, poll_interval=%ds", poll_interval)
    xray_clients: dict = {}
    while True:
        try:
            jobs = await backend.get_pending_jobs(limit=10)
            if jobs:
                logger.info("Got %d pending jobs", len(jobs))
                results = await asyncio.gather(
                    *[process_job(j, backend, xray_clients, panel_username, panel_password) for j in jobs],
                    return_exceptions=True,
                )
                for job_data, result in zip(jobs, results):
                    if isinstance(result, BaseException):
                        logger.error(
                            "Unexpected error in job %s: %s",
                            job_data.job.id,
                            result,
                        )
        except Exception:
            logger.exception("Worker loop error")
        await asyncio.sleep(poll_interval)

"""
Reconciler: сверяет состояние VPN-нод с ожидаемым состоянием из Backend.

Алгоритм (для каждой активной ноды):
  expected = active clients из Backend (filtered by node_id)
  actual   = clients из 3x-ui (list_clients на inbound)

  missing_on_node = expected_emails − actual_emails
    → create job (operation=create)

  extra_on_node = actual_emails − expected_emails
    → create job (operation=disable, без vpn_client_id)

  for common:
    if |exp.expires_at − act.expires_at| > 60 сек → create job (operation=update_expiry)
    if exp.xray_uuid != act.xray_uuid → PATCH vpn-client (прямая синхронизация UUID)

Ошибка ноды → лог, продолжаем следующую (изоляция).
"""
import logging
import uuid
from datetime import datetime, timezone

from app.backend_client import BackendClient, NodeData, VpnClientData
from app.xray_client import XrayClient, XrayClientInfo

logger = logging.getLogger(__name__)

_UUID_DRIFT_TOLERANCE_SECONDS = 60


def _dt_diff_seconds(a: datetime | None, b: datetime | None) -> float:
    if a is None and b is None:
        return 0.0
    if a is None or b is None:
        return float("inf")
    return abs((a - b).total_seconds())


async def reconcile_node(
    node: NodeData,
    expected: list[VpnClientData],
    backend: BackendClient,
    xray: XrayClient,
) -> dict:
    stats = {"created": 0, "disabled": 0, "updated": 0, "uuid_synced": 0}

    try:
        actual_clients = await xray.list_clients(node.panel_inbound_id)
    except Exception as exc:
        logger.error("reconcile_node: cannot reach node %s: %s", node.name, exc)
        return stats

    expected_map: dict[str, VpnClientData] = {c.xray_email: c for c in expected}
    actual_map: dict[str, XrayClientInfo] = {c.email: c for c in actual_clients}

    expected_emails = set(expected_map)
    actual_emails = set(actual_map)

    # --- missing on node: should exist, doesn't → schedule create
    for email in expected_emails - actual_emails:
        exp = expected_map[email]
        try:
            await backend.create_job(
                user_id=exp.user_id,
                node_id=exp.node_id,
                operation="create",
                payload={
                    "xray_email": email,
                    "expires_at": exp.expires_at.isoformat() if exp.expires_at else None,
                    "vpn_client_id": str(exp.id),
                },
            )
            stats["created"] += 1
            logger.info("reconcile: scheduled create for %s on %s", email, node.name)
        except Exception as exc:
            logger.error("reconcile: failed to create job for %s: %s", email, exc)

    # --- extra on node: exists but not expected → schedule disable
    for email in actual_emails - expected_emails:
        try:
            # Parse user_id from email format: {user_id}@balagan.vpn
            user_id_str = email.split("@")[0]
            user_id = uuid.UUID(user_id_str)
        except (ValueError, IndexError):
            logger.warning("reconcile: cannot parse user_id from email %s, skipping", email)
            continue
        try:
            await backend.create_job(
                user_id=user_id,
                node_id=node.id,
                operation="disable",
                payload={"xray_email": email},
            )
            stats["disabled"] += 1
            logger.info("reconcile: scheduled disable for extra client %s on %s", email, node.name)
        except Exception as exc:
            logger.error("reconcile: failed to create disable job for %s: %s", email, exc)

    # --- common: check for drift
    for email in expected_emails & actual_emails:
        exp = expected_map[email]
        act = actual_map[email]

        # Expiry drift → schedule update_expiry
        if _dt_diff_seconds(exp.expires_at, act.expires_at) > _UUID_DRIFT_TOLERANCE_SECONDS:
            try:
                await backend.create_job(
                    user_id=exp.user_id,
                    node_id=exp.node_id,
                    operation="update_expiry",
                    payload={
                        "xray_email": email,
                        "expires_at": exp.expires_at.isoformat() if exp.expires_at else None,
                        "vpn_client_id": str(exp.id),
                    },
                )
                stats["updated"] += 1
                logger.info("reconcile: scheduled update_expiry for %s on %s", email, node.name)
            except Exception as exc:
                logger.error("reconcile: failed to create update_expiry job for %s: %s", email, exc)

        # UUID mismatch → direct sync (3x-ui is source of truth for UUID)
        if exp.xray_uuid != act.xray_uuid:
            try:
                await backend.update_vpn_client(
                    client_id=exp.id,
                    xray_uuid=act.xray_uuid,
                    last_synced_at=datetime.now(tz=timezone.utc),
                )
                stats["uuid_synced"] += 1
                logger.info(
                    "reconcile: synced uuid for %s on %s: %s → %s",
                    email, node.name, exp.xray_uuid, act.xray_uuid,
                )
            except Exception as exc:
                logger.error("reconcile: failed to sync uuid for %s: %s", email, exc)

    return stats


async def run_reconciler_once(
    backend: BackendClient,
    panel_username: str,
    panel_password: str,
) -> None:
    logger.info("Reconciler: starting full pass")
    try:
        nodes = await backend.list_active_nodes()
        all_clients = await backend.list_active_clients()
    except Exception:
        logger.exception("Reconciler: failed to fetch data from backend")
        return

    # Group clients by node_id
    clients_by_node: dict[str, list[VpnClientData]] = {}
    for client in all_clients:
        key = str(client.node_id)
        clients_by_node.setdefault(key, []).append(client)

    total = {"created": 0, "disabled": 0, "updated": 0, "uuid_synced": 0}
    for node in nodes:
        xray = XrayClient(node.panel_url, panel_username, panel_password)
        try:
            expected = clients_by_node.get(str(node.id), [])
            stats = await reconcile_node(node, expected, backend, xray)
            for k, v in stats.items():
                total[k] = total.get(k, 0) + v
            logger.info(
                "Reconciler: node %s done — created=%d disabled=%d updated=%d uuid_synced=%d",
                node.name, stats["created"], stats["disabled"], stats["updated"], stats["uuid_synced"],
            )
        except Exception:
            logger.exception("Reconciler: unexpected error on node %s", node.name)
        finally:
            await xray.close()

    logger.info(
        "Reconciler: pass complete — total created=%d disabled=%d updated=%d uuid_synced=%d",
        total["created"], total["disabled"], total["updated"], total["uuid_synced"],
    )


async def run_reconciler_loop(
    backend: BackendClient,
    panel_username: str,
    panel_password: str,
    interval_seconds: int,
) -> None:
    import asyncio
    logger.info("Reconciler loop started, interval=%ds", interval_seconds)
    while True:
        await asyncio.sleep(interval_seconds)
        await run_reconciler_once(backend, panel_username, panel_password)

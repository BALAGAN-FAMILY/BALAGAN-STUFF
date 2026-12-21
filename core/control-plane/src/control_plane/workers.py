from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timedelta

from sqlalchemy.orm import Session, sessionmaker

from .command_retention import prune_replica_commands
from .config import Settings
from .crypto import ConfigCipher
from .dispatcher import CommandDispatcher
from .models import utcnow
from .refresh_jobs import process_one_refresh_job
from .services import CoreService
from .subscription_replica import reconcile_subscriptions

logger = logging.getLogger("control_plane.worker")


async def worker_loop(
    *,
    stop_event: asyncio.Event,
    dispatcher: CommandDispatcher,
    session_factory: sessionmaker[Session],
    public_url: str,
    command_deadline_seconds: int,
    reconcile_interval_seconds: int,
    entitlement_scan_interval_seconds: int,
    config_cipher: ConfigCipher,
    offline_after_seconds: int,
    replica_settings: Settings | None = None,
    replica_command_retention_days: int | None = None,
    poll_interval_seconds: float = 1.0,
) -> None:
    next_reconcile = utcnow()
    next_presence_scan = utcnow()
    next_entitlement_scan = utcnow()
    next_replica_scan = utcnow()
    next_retention_scan = utcnow()
    consecutive_failures = 0
    while not stop_event.is_set():
        try:
            await asyncio.to_thread(
                _process_refresh_job,
                session_factory,
                public_url,
                config_cipher,
                command_deadline_seconds,
                replica_settings,
            )
            await dispatcher.dispatch_connected()
            now = utcnow()
            if now >= next_presence_scan:
                await asyncio.to_thread(
                    _run_maintenance,
                    session_factory,
                    public_url,
                    config_cipher,
                    command_deadline_seconds,
                    "presence",
                    now,
                    offline_after_seconds,
                    replica_settings,
                )
                next_presence_scan = now + timedelta(seconds=20)
            if now >= next_entitlement_scan:
                await asyncio.to_thread(
                    _run_maintenance,
                    session_factory,
                    public_url,
                    config_cipher,
                    command_deadline_seconds,
                    "entitlement",
                    now,
                    offline_after_seconds,
                    replica_settings,
                )
                next_entitlement_scan = now + timedelta(
                    seconds=entitlement_scan_interval_seconds
                )
            if now >= next_reconcile:
                await asyncio.to_thread(
                    _run_maintenance,
                    session_factory,
                    public_url,
                    config_cipher,
                    command_deadline_seconds,
                    "reconcile",
                    now,
                    offline_after_seconds,
                    replica_settings,
                )
                next_reconcile = now + timedelta(seconds=reconcile_interval_seconds)
            if replica_settings is not None and now >= next_replica_scan:
                await asyncio.to_thread(
                    _run_maintenance,
                    session_factory,
                    public_url,
                    config_cipher,
                    command_deadline_seconds,
                    "replica",
                    now,
                    offline_after_seconds,
                    replica_settings,
                )
                next_replica_scan = now + timedelta(
                    seconds=replica_settings.subscription_replica_interval_seconds
                )
            if (
                replica_command_retention_days is not None
                and now >= next_retention_scan
            ):
                next_retention_scan = now + timedelta(minutes=1)
                await asyncio.to_thread(
                    _prune_replica_history,
                    session_factory,
                    now - timedelta(days=replica_command_retention_days),
                )
        except Exception:
            consecutive_failures += 1
            logger.exception("Core background worker iteration failed")
        else:
            consecutive_failures = 0
        delay = min(
            30.0,
            poll_interval_seconds * (2 ** min(consecutive_failures, 5)),
        )
        try:
            await asyncio.wait_for(stop_event.wait(), timeout=delay)
        except TimeoutError:
            pass


def _process_refresh_job(
    session_factory: sessionmaker[Session],
    public_url: str,
    config_cipher: ConfigCipher,
    command_deadline_seconds: int,
    replica_settings: Settings | None,
) -> None:
    with session_factory() as session:
        process_one_refresh_job(
            session,
            public_url=public_url,
            config_cipher=config_cipher,
            command_deadline_seconds=command_deadline_seconds,
            replica_settings=replica_settings,
        )


def _prune_replica_history(
    session_factory: sessionmaker[Session], cutoff: datetime
) -> None:
    with session_factory() as session:
        removed = prune_replica_commands(session, cutoff=cutoff, limit=5000)
        if removed:
            logger.info("Removed %d superseded replica commands", removed)


def _run_maintenance(
    session_factory: sessionmaker[Session],
    public_url: str,
    config_cipher: ConfigCipher,
    command_deadline_seconds: int,
    stage: str,
    now: datetime,
    offline_after_seconds: int,
    replica_settings: Settings | None,
) -> None:
    # Keep the synchronous session and all its work in the same worker thread.
    with session_factory() as session:
        service = CoreService(
            session,
            public_url=public_url,
            config_cipher=config_cipher,
            command_deadline_seconds=command_deadline_seconds,
        )
        if stage == "presence":
            service.mark_stale_nodes_offline(
                now=now, offline_after_seconds=offline_after_seconds
            )
        elif stage == "entitlement":
            service.suspend_expired_users(now)
        elif stage == "reconcile":
            service.mark_due_users_deleting(now)
            service.reconcile(now)
        elif stage == "replica" and replica_settings is not None:
            reconcile_subscriptions(session, service, replica_settings)
        else:
            raise ValueError(f"unknown maintenance stage: {stage}")

from __future__ import annotations

import asyncio
import logging
from datetime import timedelta

from sqlalchemy.orm import Session, sessionmaker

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
    poll_interval_seconds: float = 1.0,
) -> None:
    next_reconcile = utcnow()
    next_presence_scan = utcnow()
    next_entitlement_scan = utcnow()
    next_replica_scan = utcnow()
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
                with session_factory() as session:
                    CoreService(
                        session,
                        public_url=public_url,
                        config_cipher=config_cipher,
                        command_deadline_seconds=command_deadline_seconds,
                    ).mark_stale_nodes_offline(
                        now=now, offline_after_seconds=offline_after_seconds
                    )
                next_presence_scan = now + timedelta(seconds=20)
            if now >= next_entitlement_scan:
                with session_factory() as session:
                    CoreService(
                        session,
                        public_url=public_url,
                        config_cipher=config_cipher,
                        command_deadline_seconds=command_deadline_seconds,
                    ).suspend_expired_users(now)
                next_entitlement_scan = now + timedelta(
                    seconds=entitlement_scan_interval_seconds
                )
            if now >= next_reconcile:
                with session_factory() as session:
                    service = CoreService(
                        session,
                        public_url=public_url,
                        config_cipher=config_cipher,
                        command_deadline_seconds=command_deadline_seconds,
                    )
                    service.mark_due_users_deleting(now)
                    service.reconcile(now)
                next_reconcile = now + timedelta(seconds=reconcile_interval_seconds)
            if replica_settings is not None and now >= next_replica_scan:
                with session_factory() as session:
                    replica_service = CoreService(
                        session,
                        public_url=public_url,
                        config_cipher=config_cipher,
                        command_deadline_seconds=command_deadline_seconds,
                    )
                    reconcile_subscriptions(session, replica_service, replica_settings)
                next_replica_scan = now + timedelta(
                    seconds=replica_settings.subscription_replica_interval_seconds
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

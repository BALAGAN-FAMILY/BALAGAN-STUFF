from __future__ import annotations

import asyncio
from datetime import timedelta

from sqlalchemy.orm import Session, sessionmaker

from .crypto import ConfigCipher
from .dispatcher import CommandDispatcher
from .models import utcnow
from .services import CoreService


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
) -> None:
    next_reconcile = utcnow()
    next_presence_scan = utcnow()
    next_entitlement_scan = utcnow()
    while not stop_event.is_set():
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
        try:
            await asyncio.wait_for(stop_event.wait(), timeout=1)
        except TimeoutError:
            pass

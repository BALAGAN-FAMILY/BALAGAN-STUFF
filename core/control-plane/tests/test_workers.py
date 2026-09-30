import asyncio
import logging
from contextlib import AbstractContextManager

import control_plane.workers as workers


class FakeDispatcher:
    def __init__(self, stop_event: asyncio.Event) -> None:
        self.stop_event = stop_event
        self.calls = 0

    async def dispatch_connected(self) -> None:
        self.calls += 1
        if self.calls == 1:
            raise RuntimeError("temporary database outage")
        self.stop_event.set()


class FakeSessionContext(AbstractContextManager):
    def __enter__(self):
        return object()

    def __exit__(self, exc_type, exc_value, traceback) -> None:
        return None


class FakeCoreService:
    def __init__(self, *args, **kwargs) -> None:
        pass

    def mark_stale_nodes_offline(self, **kwargs) -> None:
        pass

    def suspend_expired_users(self, now) -> None:
        pass

    def mark_due_users_deleting(self, now) -> None:
        pass

    def reconcile(self, now) -> None:
        pass


def test_worker_recovers_after_temporary_database_error(monkeypatch, caplog) -> None:
    stop_event = asyncio.Event()
    dispatcher = FakeDispatcher(stop_event)
    monkeypatch.setattr(workers, "CoreService", FakeCoreService)
    monkeypatch.setattr(workers, "_process_refresh_job", lambda *args: None)

    with caplog.at_level(logging.ERROR, logger="control_plane.worker"):
        asyncio.run(
            asyncio.wait_for(
                workers.worker_loop(
                    stop_event=stop_event,
                    dispatcher=dispatcher,
                    session_factory=lambda: FakeSessionContext(),
                    public_url="https://core.example",
                    command_deadline_seconds=3600,
                    reconcile_interval_seconds=30,
                    entitlement_scan_interval_seconds=30,
                    config_cipher=object(),
                    offline_after_seconds=60,
                    poll_interval_seconds=0.001,
                ),
                timeout=1,
            )
        )

    assert dispatcher.calls == 2
    assert "Core background worker iteration failed" in caplog.text


def test_worker_runs_subscription_reconciliation_on_startup(monkeypatch) -> None:
    from types import SimpleNamespace

    class NoopDispatcher:
        async def dispatch_connected(self) -> None:
            pass

    stop_event = asyncio.Event()
    calls: list[object] = []
    monkeypatch.setattr(workers, "CoreService", FakeCoreService)
    monkeypatch.setattr(workers, "_process_refresh_job", lambda *args: None)

    def record_reconciliation(session, service, settings) -> None:
        calls.append(settings)
        stop_event.set()

    monkeypatch.setattr(workers, "reconcile_subscriptions", record_reconciliation)
    replica_settings = SimpleNamespace(subscription_replica_interval_seconds=60)
    asyncio.run(
        asyncio.wait_for(
            workers.worker_loop(
                stop_event=stop_event,
                dispatcher=NoopDispatcher(),
                session_factory=lambda: FakeSessionContext(),
                public_url="https://core.example",
                command_deadline_seconds=3600,
                reconcile_interval_seconds=3600,
                entitlement_scan_interval_seconds=30,
                config_cipher=object(),
                offline_after_seconds=60,
                replica_settings=replica_settings,
            ),
            timeout=1,
        )
    )
    assert calls == [replica_settings]

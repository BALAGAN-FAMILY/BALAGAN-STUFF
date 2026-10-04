from __future__ import annotations

import asyncio
import time
from datetime import UTC, timedelta

from sqlalchemy import select

from control_plane.dispatcher import CommandDispatcher
from control_plane.models import Command, CommandOutbox, utcnow

from .helpers import seeded_service


class FakeGateway:
    def __init__(self) -> None:
        self.connected = False
        self.messages: list[dict] = []

    def is_connected(self, _node_id: str) -> bool:
        return self.connected

    async def send(self, _node_id: str, message: dict) -> bool:
        self.messages.append(message)
        return True

    def connected_node_ids(self) -> tuple[str, ...]:
        return ("unused",) if self.connected else ()


def test_outbox_survives_offline_node_and_delivers_at_least_once(
    session_factory,
) -> None:
    service, node_id, session = seeded_service(session_factory, "test-xhttp")
    service.create_user()
    gateway = FakeGateway()
    dispatcher = CommandDispatcher(session_factory, gateway)  # type: ignore[arg-type]
    assert asyncio.run(dispatcher.dispatch_node(node_id)) == 0
    outbox = session.scalar(select(CommandOutbox))
    assert outbox is not None and outbox.status == "pending"

    gateway.connected = True
    assert asyncio.run(dispatcher.dispatch_node(str(node_id))) == 1
    assert gateway.messages[0]["type"] == "command"
    session.refresh(outbox)
    assert outbox.status == "delivered"
    assert outbox.available_at.replace(tzinfo=UTC) >= utcnow() + timedelta(seconds=25)

    outbox.available_at = utcnow() - timedelta(seconds=1)
    session.commit()
    assert asyncio.run(dispatcher.dispatch_node(node_id)) == 1
    assert (
        gateway.messages[0]["payload"]["command_id"]
        == gateway.messages[1]["payload"]["command_id"]
    )
    session.refresh(outbox)
    assert outbox.available_at.replace(tzinfo=UTC) >= utcnow() + timedelta(seconds=55)


def test_pending_user_command_precedes_subscription_replica(
    session_factory,
) -> None:
    service, node_id, session = seeded_service(session_factory, "test-xhttp")
    service.create_user()
    replica = session.scalar(select(Command).order_by(Command.id))
    assert replica is not None
    replica.command_type = "subscription.upsert"
    service.create_user()
    session.commit()
    gateway = FakeGateway()
    gateway.connected = True
    dispatcher = CommandDispatcher(session_factory, gateway)  # type: ignore[arg-type]
    assert asyncio.run(dispatcher.dispatch_node(node_id, limit=1)) == 1
    assert gateway.messages[0]["payload"]["command_id"] != replica.id


def test_disconnect_leaves_claimed_commands_retryable(session_factory) -> None:
    service, node_id, session = seeded_service(session_factory, "test-xhttp")
    service.create_user()
    service.create_user()

    class DisconnectingGateway(FakeGateway):
        async def send(self, node_id: str, message: dict) -> bool:
            if self.messages:
                return False
            return await super().send(node_id, message)

    gateway = DisconnectingGateway()
    gateway.connected = True
    dispatcher = CommandDispatcher(session_factory, gateway)  # type: ignore[arg-type]
    assert asyncio.run(dispatcher.dispatch_node(node_id, limit=2)) == 1
    rows = session.scalars(select(CommandOutbox).order_by(CommandOutbox.id)).all()
    for row in rows:
        session.refresh(row)
    assert [row.status for row in rows] == ["delivered", "delivered"]
    assert all(row.available_at.replace(tzinfo=UTC) > utcnow() for row in rows)


def test_slow_claim_does_not_block_websocket_event_loop(
    session_factory, monkeypatch
) -> None:
    gateway = FakeGateway()
    gateway.connected = True
    dispatcher = CommandDispatcher(session_factory, gateway)  # type: ignore[arg-type]

    def slow_claim(_node_id: int, _limit: int) -> list[dict]:
        time.sleep(0.3)
        return []

    monkeypatch.setattr(dispatcher, "_claim_node", slow_claim)

    async def check() -> None:
        started = time.monotonic()
        task = asyncio.create_task(dispatcher.dispatch_node(1))
        await asyncio.sleep(0.05)
        assert time.monotonic() - started < 0.2
        await task

    asyncio.run(check())


def test_failed_assignment_is_repaired_with_new_command(session_factory) -> None:
    service, node_id, session = seeded_service(session_factory, "test-xhttp")
    user, _ = service.create_user()
    command = session.scalar(select(Command).where(Command.user_id == user.id))
    assert command is not None
    service.apply_command_result(
        node_id,
        {
            "command_id": command.id,
            "status": "failed",
            "desired_revision": command.desired_revision,
            "applied_revision": None,
            "effects": [
                {
                    "inbound_instance_id": "test-xhttp",
                    "status": "failed",
                    "error": {"code": "TEST_FAILURE", "retryable": False},
                }
            ],
            "client_configs": [],
        },
    )
    assert service.reconcile() == 1
    commands = session.scalars(
        select(Command).where(Command.user_id == user.id).order_by(Command.created_at)
    ).all()
    assert len(commands) == 2
    assert commands[0].id != commands[1].id

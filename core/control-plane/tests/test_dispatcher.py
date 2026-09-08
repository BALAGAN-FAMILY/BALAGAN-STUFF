from __future__ import annotations

import asyncio
from datetime import timedelta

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

    outbox.available_at = utcnow() - timedelta(seconds=1)
    session.commit()
    assert asyncio.run(dispatcher.dispatch_node(node_id)) == 1
    assert (
        gateway.messages[0]["payload"]["command_id"]
        == gateway.messages[1]["payload"]["command_id"]
    )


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

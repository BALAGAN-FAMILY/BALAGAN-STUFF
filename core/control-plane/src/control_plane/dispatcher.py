from __future__ import annotations

import asyncio
from datetime import timedelta
from typing import Any

from sqlalchemy import case, select
from sqlalchemy.orm import Session, sessionmaker

from .gateway import NodeGateway
from .models import Command, CommandOutbox, Node, utcnow
from .rotation_fencing import command_dispatch_fenced, lock_node


class CommandDispatcher:
    def __init__(
        self, session_factory: sessionmaker[Session], gateway: NodeGateway
    ) -> None:
        self.session_factory = session_factory
        self.gateway = gateway

    async def dispatch_node(self, node_id: int | str, limit: int = 5) -> int:
        connection_node_id = str(node_id)
        if not self.gateway.is_connected(connection_node_id):
            return 0
        messages = await asyncio.to_thread(self._claim_node, int(node_id), limit)
        sent = 0
        for message in messages:
            if not self.gateway.is_connected(connection_node_id):
                break
            if not await self.gateway.send(connection_node_id, message):
                break
            sent += 1
        return sent

    def _claim_node(self, database_node_id: int, limit: int) -> list[dict[str, Any]]:
        now = utcnow()
        messages: list[dict[str, Any]] = []
        with self.session_factory() as session:
            lock_node(session, database_node_id)
            if command_dispatch_fenced(session, database_node_id):
                return []
            node = session.get(Node, database_node_id)
            if node is None or node.status != "active":
                return []
            retry_reserve = min(5, limit // 5)
            pending = session.execute(
                select(CommandOutbox, Command)
                .join(Command, CommandOutbox.command_id == Command.id)
                .where(
                    Command.node_id == database_node_id,
                    CommandOutbox.status == "pending",
                    CommandOutbox.available_at <= now,
                    Command.status.not_in(["succeeded", "failed", "expired"]),
                )
                .order_by(
                    case((Command.command_type.like("user.%"), 0), else_=1),
                    Command.created_at,
                    Command.id,
                )
                .limit(limit - retry_reserve)
                .with_for_update(of=CommandOutbox, skip_locked=True)
            ).all()
            retry_limit = min(5, max(0, limit - len(pending)))
            retries = session.execute(
                select(CommandOutbox, Command)
                .join(Command, CommandOutbox.command_id == Command.id)
                .where(
                    Command.node_id == database_node_id,
                    CommandOutbox.status == "delivered",
                    CommandOutbox.available_at <= now,
                    Command.status.not_in(["succeeded", "failed", "expired"]),
                )
                .order_by(CommandOutbox.available_at, CommandOutbox.id)
                .limit(retry_limit)
                .with_for_update(of=CommandOutbox, skip_locked=True)
            ).all()
            for outbox, command in [*pending, *retries]:
                if (
                    node.rotation_id is not None
                    and command.command_type != "node.probe"
                ):
                    command.status = "failed"
                    outbox.status = "completed"
                    continue
                deadline = command.deadline
                if deadline.tzinfo is None:
                    deadline = deadline.replace(tzinfo=now.tzinfo)
                if deadline <= now:
                    command.status = "expired"
                    outbox.status = "completed"
                    continue
                command.status = "delivered"
                command.attempt_count += 1
                outbox.status = "delivered"
                outbox.attempt_count += 1
                outbox.delivered_at = now
                retry_seconds = min(300, 30 * 2 ** min(outbox.attempt_count - 1, 4))
                outbox.available_at = now + timedelta(seconds=retry_seconds)
                messages.append(command.payload)
            session.commit()
        return messages

    async def dispatch_connected(self) -> int:
        sent = 0
        for node_id in self.gateway.connected_node_ids():
            sent += await self.dispatch_node(node_id)
        return sent

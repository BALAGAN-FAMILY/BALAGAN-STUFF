from __future__ import annotations

from datetime import timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from .gateway import NodeGateway
from .models import Command, CommandOutbox, utcnow


class CommandDispatcher:
    def __init__(
        self, session_factory: sessionmaker[Session], gateway: NodeGateway
    ) -> None:
        self.session_factory = session_factory
        self.gateway = gateway

    async def dispatch_node(self, node_id: int | str, limit: int = 100) -> int:
        connection_node_id = str(node_id)
        if not self.gateway.is_connected(connection_node_id):
            return 0
        database_node_id = int(node_id)
        now = utcnow()
        sent = 0
        with self.session_factory() as session:
            rows = session.execute(
                select(CommandOutbox, Command)
                .join(Command, CommandOutbox.command_id == Command.id)
                .where(
                    Command.node_id == database_node_id,
                    CommandOutbox.status.in_(["pending", "delivered"]),
                    CommandOutbox.available_at <= now,
                    Command.status.not_in(["succeeded", "failed", "expired"]),
                )
                .order_by(Command.created_at, Command.id)
                .limit(limit)
            ).all()
            for outbox, command in rows:
                deadline = command.deadline
                if deadline.tzinfo is None:
                    deadline = deadline.replace(tzinfo=now.tzinfo)
                if deadline <= now:
                    command.status = "expired"
                    outbox.status = "completed"
                    continue
                if not await self.gateway.send(connection_node_id, command.payload):
                    break
                command.status = "delivered"
                command.attempt_count += 1
                outbox.status = "delivered"
                outbox.attempt_count += 1
                outbox.delivered_at = now
                outbox.available_at = now + timedelta(seconds=5)
                sent += 1
            session.commit()
        return sent

    async def dispatch_connected(self) -> int:
        sent = 0
        for node_id in self.gateway.connected_node_ids():
            sent += await self.dispatch_node(node_id)
        return sent

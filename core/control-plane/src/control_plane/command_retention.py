"""Remove superseded durable subscription replica history in bounded batches."""

from datetime import datetime

from sqlalchemy import delete, select, text
from sqlalchemy.orm import Session, aliased

from .models import Command, CommandOutbox
from .services import TERMINAL_COMMAND_STATES


def prune_replica_commands(session: Session, *, cutoff: datetime, limit: int) -> int:
    if session.get_bind().dialect.name == "postgresql":
        session.execute(text("SET LOCAL lock_timeout = '2s'"))
        session.execute(text("SET LOCAL statement_timeout = '10s'"))
    # Delivery uses the latest command of each type; refresh checks the latest
    # 20 successful upserts. Keep at least that much history per replica key.
    newer = aliased(Command)
    enough_history = (
        select(newer.id)
        .where(
            newer.node_id == Command.node_id,
            newer.subscription_id == Command.subscription_id,
            newer.command_type == Command.command_type,
            newer.id > Command.id,
            newer.status == "succeeded",
        )
        .order_by(newer.id.desc())
        .offset(19)
        .limit(1)
        .exists()
    )
    ids = list(
        session.scalars(
            select(Command.id)
            .join(CommandOutbox, CommandOutbox.command_id == Command.id)
            .where(
                Command.command_type.in_(
                    ("subscription.upsert", "subscription.delete")
                ),
                Command.status.in_(TERMINAL_COMMAND_STATES),
                Command.updated_at < cutoff,
                CommandOutbox.status == "completed",
                enough_history,
            )
            .order_by(Command.id)
            .limit(limit)
            .with_for_update(of=Command, skip_locked=True)
        )
    )
    if ids:
        session.execute(delete(CommandOutbox).where(CommandOutbox.command_id.in_(ids)))
        session.execute(delete(Command).where(Command.id.in_(ids)))
    session.commit()
    return len(ids)

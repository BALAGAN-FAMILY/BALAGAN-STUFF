"""Small dependency-free guards shared by rotation service and command producers."""

from sqlalchemy import select
from sqlalchemy.orm import Session

from .models import Node, NodeRotation


def lock_node(session: Session, node_id: int) -> None:
    session.execute(select(Node.id).where(Node.id == node_id).with_for_update()).first()


def command_creation_fenced(session: Session, node_id: int) -> bool:
    return (
        session.scalar(
            select(NodeRotation.id)
            .where(
                NodeRotation.target_node_id == node_id,
                NodeRotation.active_slot.is_not(None),
                NodeRotation.commands_fenced.is_(True),
            )
            .limit(1)
        )
        is not None
    )


def command_dispatch_fenced(session: Session, node_id: int) -> bool:
    return (
        session.scalar(
            select(NodeRotation.id)
            .where(
                NodeRotation.target_node_id == node_id,
                NodeRotation.active_slot.is_not(None),
                NodeRotation.dispatch_fenced.is_(True),
            )
            .limit(1)
        )
        is not None
    )

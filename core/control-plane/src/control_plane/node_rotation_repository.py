from __future__ import annotations

from typing import Any
from uuid import UUID

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from .models import AuditLog, Node, NodeRotation, NodeRotationEvent, utcnow


class RotationRepository:
    def __init__(self, session: Session) -> None:
        self.session = session

    def get(self, operation_id: UUID) -> NodeRotation | None:
        return self.session.scalar(
            select(NodeRotation)
            .where(NodeRotation.id == operation_id)
            .execution_options(populate_existing=True)
        )

    def current(
        self, source_name: str, *, active_only: bool = False
    ) -> NodeRotation | None:
        query = select(NodeRotation).where(NodeRotation.source_name == source_name)
        if active_only:
            query = query.where(NodeRotation.active_slot == source_name)
        return self.session.scalar(
            query.order_by(
                NodeRotation.created_at.desc(), NodeRotation.id.desc()
            ).limit(1)
        )

    def retry(self, operation_id: UUID) -> NodeRotation | None:
        return self.session.scalar(
            select(NodeRotation).where(NodeRotation.retry_of_id == operation_id)
        )

    def node(self, source_name: str) -> Node | None:
        return self.session.scalar(
            select(Node).where(Node.name == source_name, Node.status == "active")
        )

    def lock_node(self, node_id: int) -> None:
        self.session.execute(
            select(Node.id).where(Node.id == node_id).with_for_update()
        ).first()

    def record(
        self,
        operation: NodeRotation,
        *,
        previous_stage: str | None,
        notify: bool = True,
    ) -> None:
        self.session.add(
            NodeRotationEvent(
                operation_id=operation.id,
                sequence=operation.version,
                event_type="prepared"
                if previous_stage is None
                else "stage_changed"
                if previous_stage != operation.stage
                else "checkpoint",
                stage=operation.stage,
                notification_pending=notify,
            )
        )
        self.session.add(
            AuditLog(
                actor=f"family:{operation.actor_admin_id}",
                operation="node_rotation.transition",
                target_type="node_rotation",
                target_id=str(operation.id),
                before={"stage": previous_stage} if previous_stage else None,
                after={
                    "stage": operation.stage,
                    "version": operation.version,
                    "approved_by": operation.approved_by,
                    "rejected_by": operation.rejected_by,
                    "cancelled_by": operation.cancelled_by,
                },
            )
        )

    def compare_and_set(self, operation: NodeRotation, values: dict[str, Any]) -> bool:
        result = self.session.execute(
            update(NodeRotation)
            .where(
                NodeRotation.id == operation.id,
                NodeRotation.stage == operation.stage,
                NodeRotation.version == operation.version,
            )
            .values(**values, version=operation.version + 1, updated_at=utcnow())
            .execution_options(synchronize_session=False)
        )
        return result.rowcount == 1

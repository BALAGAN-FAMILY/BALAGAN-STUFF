from __future__ import annotations

from collections.abc import Callable, Iterator
from datetime import datetime
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException, Response
from pydantic import BaseModel, ConfigDict, Field, StrictBool
from sqlalchemy.orm import Session, sessionmaker

from . import node_rotations as rotations
from .config import Settings
from .crypto import ConfigCipher, ConfigCipherError
from .models import NodeRotation
from .services import InvalidTransition, NotFound


class PrepareRotationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    source_name: str = Field(default="neth1", pattern=r"^[a-z0-9][a-z0-9.-]{2,62}$")


class ConfirmRotationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    confirmed: StrictBool


class NodeRotationResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    target_node_id: int
    source_name: str
    stage: str
    version: int
    candidate_ip: str | None
    test_hostname: str | None
    test_subscription_url: str | None
    old_retirement_mode: Literal["manual", "managed"]
    switched_at: datetime | None
    retirement_at: datetime | None
    cleanup_completed_at: datetime | None
    failure_code: str | None
    failed_stage: str | None
    created_at: datetime
    updated_at: datetime
    completed_at: datetime | None
    can_retry: bool = False


def rotation_response(
    operation: NodeRotation, cipher: ConfigCipher
) -> NodeRotationResponse:
    # Never pass an ORM entity containing ciphertext to automatic JSON serialization.
    data = {
        key: getattr(operation, key)
        for key in NodeRotationResponse.model_fields
        if key not in {"test_subscription_url", "can_retry"}
    }
    preview = None
    if operation.stage == "awaiting_test" and operation.test_subscription_url:
        try:
            preview = cipher.decrypt(operation.test_subscription_url)
        except ConfigCipherError:
            raise HTTPException(
                status_code=503, detail="rotation preview unavailable"
            ) from None
    return NodeRotationResponse(
        **data,
        test_subscription_url=preview,
        can_retry=operation.stage == "rejected"
        and operation.cleanup_completed_at is not None,
    )


def build_node_rotation_router(
    *,
    settings: Settings,
    session_factory: sessionmaker[Session],
    config_cipher: ConfigCipher,
    require_family: Callable,
) -> APIRouter:
    def rotation_actor(
        actor_id: int = Header(alias="X-Family-Admin-Id", gt=0, le=2**63 - 1),
    ) -> int:
        if not settings.node_rotation_admin_ids:
            raise HTTPException(
                status_code=503, detail="rotation administrators are not configured"
            )
        if actor_id not in settings.node_rotation_admin_ids:
            raise HTTPException(
                status_code=403, detail="rotation administrator is not allowed"
            )
        return actor_id

    def no_store(response: Response) -> None:
        response.headers["Cache-Control"] = "no-store"

    router = APIRouter(
        prefix="/api/v1/family/node-rotations",
        dependencies=[
            Depends(require_family),
            Depends(rotation_actor),
            Depends(no_store),
        ],
    )

    def get_session() -> Iterator[Session]:
        with session_factory() as session:
            yield session

    def require_source(source: str) -> None:
        if source not in settings.node_rotation_source_names:
            raise HTTPException(
                status_code=404, detail="rotation source is not configured"
            )

    def checked_operation(session: Session, op_id: UUID) -> NodeRotation:
        operation = rotations.get_operation(session, op_id)
        require_source(operation.source_name)
        return operation

    def result(callback: Callable[[], NodeRotation]) -> NodeRotationResponse:
        try:
            return rotation_response(callback(), config_cipher)
        except NotFound as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except InvalidTransition as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

    @router.get("", response_model=NodeRotationResponse | None)
    def current(source_name: str = "neth1", session: Session = Depends(get_session)):
        require_source(source_name)
        operation = rotations.current_operation(session, source_name)
        return rotation_response(operation, config_cipher) if operation else None

    @router.post("/prepare", response_model=NodeRotationResponse)
    def prepare(
        request: PrepareRotationRequest,
        actor_id: int = Depends(rotation_actor),
        session: Session = Depends(get_session),
    ):
        require_source(request.source_name)
        return result(
            lambda: rotations.prepare_operation(session, request.source_name, actor_id)
        )

    @router.get("/{op_id}", response_model=NodeRotationResponse)
    def get(op_id: UUID, session: Session = Depends(get_session)):
        return result(lambda: checked_operation(session, op_id))

    @router.post("/{op_id}/start", response_model=NodeRotationResponse)
    def start(
        op_id: UUID,
        request: ConfirmRotationRequest,
        session: Session = Depends(get_session),
    ):
        if not request.confirmed:
            raise HTTPException(
                status_code=409, detail="start requires explicit cost confirmation"
            )
        return result(
            lambda: (
                checked_operation(session, op_id),
                rotations.start_operation(session, op_id),
            )[1]
        )

    @router.post("/{op_id}/approve", response_model=NodeRotationResponse)
    def approve(
        op_id: UUID,
        actor_id: int = Depends(rotation_actor),
        session: Session = Depends(get_session),
    ):
        return result(
            lambda: (
                checked_operation(session, op_id),
                rotations.approve_operation(session, op_id, actor_id),
            )[1]
        )

    @router.post("/{op_id}/reject", response_model=NodeRotationResponse)
    def reject(
        op_id: UUID,
        request: ConfirmRotationRequest,
        actor_id: int = Depends(rotation_actor),
        session: Session = Depends(get_session),
    ):
        if not request.confirmed:
            raise HTTPException(status_code=409, detail="reject requires confirmation")
        return result(
            lambda: (
                checked_operation(session, op_id),
                rotations.reject_operation(session, op_id, actor_id),
            )[1]
        )

    @router.post("/{op_id}/cancel", response_model=NodeRotationResponse)
    def cancel(
        op_id: UUID,
        request: ConfirmRotationRequest,
        actor_id: int = Depends(rotation_actor),
        session: Session = Depends(get_session),
    ):
        if not request.confirmed:
            raise HTTPException(status_code=409, detail="cancel requires confirmation")
        return result(
            lambda: (
                checked_operation(session, op_id),
                rotations.cancel_operation(session, op_id, actor_id),
            )[1]
        )

    @router.post("/{op_id}/recover", response_model=NodeRotationResponse)
    def recover(
        op_id: UUID,
        request: ConfirmRotationRequest,
        actor_id: int = Depends(rotation_actor),
        session: Session = Depends(get_session),
    ):
        if not request.confirmed:
            raise HTTPException(
                status_code=409,
                detail="recovery requires explicit cleanup or rollback confirmation",
            )
        return result(
            lambda: (
                checked_operation(session, op_id),
                rotations.recover_operation(session, op_id, actor_id),
            )[1]
        )

    @router.post("/{op_id}/retry", response_model=NodeRotationResponse)
    def retry(
        op_id: UUID,
        actor_id: int = Depends(rotation_actor),
        session: Session = Depends(get_session),
    ):
        return result(
            lambda: (
                checked_operation(session, op_id),
                rotations.retry_operation(session, op_id, actor_id),
            )[1]
        )

    return router

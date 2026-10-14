from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import secrets
import uuid
from collections.abc import Iterator
from datetime import timedelta
from typing import Any

from fastapi import (
    APIRouter,
    Depends,
    Header,
    HTTPException,
    Response,
    WebSocket,
    WebSocketDisconnect,
)
from sqlalchemy.orm import Session, sessionmaker

from .config import Settings
from .crypto import ConfigCipher
from .delivery import delivery_status
from .dispatcher import CommandDispatcher
from .enrollment import EnrollmentAuthority
from .gateway import NodeGateway
from .messages import envelope, timestamp
from .models import Node, Subscription
from .refresh_jobs import create_refresh_job, get_refresh_job
from .schemas import (
    BulkRefreshResponse,
    CertificateRotationRequest,
    CreateFamilySubscriptionRequest,
    CreateNodeRequest,
    CreateRefreshJobRequest,
    CreateUserRequest,
    DeviceUsageRequest,
    EnrollmentRequest,
    EnrollmentTokenRequest,
    EnrollmentTokenResponse,
    FamilySubscriptionResponse,
    NodeResponse,
    RefreshJobResponse,
    SetEntitlementRequest,
    UnblockDevicesRequest,
    UserResponse,
)
from .services import CoreService, InvalidTransition, NotFound, token_hash
from .subscription_replica import render_subscription


def build_router(
    *,
    settings: Settings,
    session_factory: sessionmaker[Session],
    gateway: NodeGateway,
    dispatcher: CommandDispatcher,
    config_cipher: ConfigCipher,
) -> APIRouter:
    router = APIRouter()
    logger = logging.getLogger(__name__)

    def require_admin(
        supplied_key: str | None = Header(default=None, alias="X-Admin-Key"),
    ) -> None:
        configured_key = settings.admin_api_key
        if configured_key is None:
            raise HTTPException(status_code=503, detail="admin API is not configured")
        if supplied_key is None or not secrets.compare_digest(
            supplied_key, configured_key.get_secret_value()
        ):
            raise HTTPException(status_code=403, detail="invalid admin API key")

    admin = APIRouter(prefix="/api/v1", dependencies=[Depends(require_admin)])

    def require_family(
        supplied_key: str | None = Header(default=None, alias="X-Family-Key"),
    ) -> None:
        configured_key = settings.family_api_key
        if configured_key is None or not configured_key.get_secret_value():
            raise HTTPException(status_code=503, detail="family API is not configured")
        if settings.admin_api_key and secrets.compare_digest(
            configured_key.get_secret_value(),
            settings.admin_api_key.get_secret_value(),
        ):
            raise HTTPException(
                status_code=503, detail="family API key must be distinct"
            )
        if supplied_key is None or not secrets.compare_digest(
            supplied_key, configured_key.get_secret_value()
        ):
            raise HTTPException(status_code=403, detail="invalid family API key")

    family = APIRouter(prefix="/api/v1/family", dependencies=[Depends(require_family)])

    def family_actor(
        actor_id: int = Header(alias="X-Family-Admin-Id", gt=0, le=2**63 - 1),
    ) -> int:
        return actor_id

    def get_session() -> Iterator[Session]:
        with session_factory() as session:
            yield session

    def node_is_active(node_id: str) -> bool:
        with session_factory() as session:
            node = session.get(Node, int(node_id))
            return node is not None and node.status == "active"

    def set_node_connection(node_id: str, connected: bool) -> int | None:
        with session_factory() as session:
            node = session.get(Node, int(node_id))
            if node is None:
                return None
            node.connected = connected
            if connected:
                node.last_seen = _now()
            desired_revision = node.desired_revision
            session.commit()
            return desired_revision

    def service(session: Session) -> CoreService:
        return CoreService(
            session,
            public_url=settings.public_url,
            config_cipher=config_cipher,
            command_deadline_seconds=settings.command_deadline_seconds,
            device_hmac_key=(
                settings.client_config_fernet_key.get_secret_value().encode()
                if settings.client_config_fernet_key
                else None
            ),
        )

    def enrollment(session: Session) -> EnrollmentAuthority:
        return EnrollmentAuthority(
            session,
            ca_certificate_path=settings.ca_certificate_path,
            ca_private_key_path=settings.ca_private_key_path,
            public_url=settings.public_url,
            certificate_lifetime_days=settings.certificate_lifetime_days,
        )

    @router.get("/health")
    def health() -> dict[str, str]:
        return {"status": "ok"}

    @admin.post("/nodes", response_model=NodeResponse, status_code=201)
    def create_node(
        request: CreateNodeRequest, session: Session = Depends(get_session)
    ) -> Node:
        try:
            return service(session).register_node(request.name, request.pool)
        except Exception as exc:
            _raise_domain(exc)

    def family_response(user: Subscription) -> FamilySubscriptionResponse:
        raw_token = (
            config_cipher.decrypt(user.token.encrypted_token)
            if user.status == "active" and user.token.encrypted_token
            else None
        )
        base = settings.subscription_public_url
        return FamilySubscriptionResponse(
            subscription_id=user.id,
            label=user.family_label or "",
            status=user.status,
            subscription_url=(
                f"{base.rstrip('/')}/subscription/{raw_token}"
                if base and raw_token
                else None
            ),
        )

    @family.post(
        "/subscriptions",
        response_model=FamilySubscriptionResponse,
        status_code=201,
    )
    def create_family_subscription(
        request: CreateFamilySubscriptionRequest,
        actor_id: int = Depends(family_actor),
        session: Session = Depends(get_session),
    ) -> FamilySubscriptionResponse:
        if not settings.subscription_public_url:
            raise HTTPException(
                status_code=503, detail="subscription edge URL is not configured"
            )
        try:
            user, _ = service(session).create_family_subscription(
                request.label, actor_telegram_id=actor_id
            )
            return family_response(user)
        except Exception as exc:
            _raise_domain(exc)

    @family.get("/subscriptions", response_model=list[FamilySubscriptionResponse])
    def list_family_subscriptions(
        actor_id: int = Depends(family_actor),
        session: Session = Depends(get_session),
    ) -> list[FamilySubscriptionResponse]:
        users = service(session).family_subscriptions(actor_telegram_id=actor_id)
        return [family_response(user) for user in users]

    @family.get(
        "/subscriptions/{subscription_id}", response_model=FamilySubscriptionResponse
    )
    def get_family_subscription(
        subscription_id: int,
        actor_id: int = Depends(family_actor),
        session: Session = Depends(get_session),
    ) -> FamilySubscriptionResponse:
        try:
            return family_response(
                service(session).get_family_subscription(
                    subscription_id, actor_telegram_id=actor_id
                )
            )
        except Exception as exc:
            _raise_domain(exc)

    @family.post(
        "/subscriptions/{subscription_id}/revoke",
        response_model=FamilySubscriptionResponse,
    )
    def revoke_family_subscription(
        subscription_id: int,
        actor_id: int = Depends(family_actor),
        session: Session = Depends(get_session),
    ) -> FamilySubscriptionResponse:
        try:
            user = service(session).revoke_family_subscription(
                subscription_id, actor_telegram_id=actor_id
            )
            return family_response(user)
        except Exception as exc:
            _raise_domain(exc)

    @admin.post(
        "/enrollment-tokens",
        response_model=EnrollmentTokenResponse,
        status_code=201,
    )
    def create_enrollment_token(
        request: EnrollmentTokenRequest, session: Session = Depends(get_session)
    ) -> EnrollmentTokenResponse:
        raw, expires_at = enrollment(session).create_token(
            name=request.name, pool=request.pool, ttl_seconds=request.ttl_seconds
        )
        return EnrollmentTokenResponse(token=raw, expires_at=expires_at)

    @router.post("/control/v1/enroll", status_code=201)
    def enroll_node(
        request: EnrollmentRequest, session: Session = Depends(get_session)
    ) -> dict[str, Any]:
        try:
            return enrollment(session).enroll(request)
        except Exception as exc:
            _raise_domain(exc)

    @router.post("/control/v1/certificate/rotate")
    def rotate_node_certificate(
        request: CertificateRotationRequest,
        session: Session = Depends(get_session),
        trusted_node_id: str | None = Header(
            default=None, alias=settings.trusted_node_header
        ),
    ) -> dict[str, Any]:
        if trusted_node_id is None:
            raise HTTPException(
                status_code=403, detail="verified node identity required"
            )
        try:
            return enrollment(session).rotate(trusted_node_id, request)
        except Exception as exc:
            _raise_domain(exc)

    @admin.post("/users", response_model=UserResponse, status_code=201)
    @admin.post("/subscriptions", response_model=UserResponse, status_code=201)
    def create_user(
        request: CreateUserRequest,
        session: Session = Depends(get_session),
        idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    ) -> UserResponse:
        user, raw_token = service(session).create_user(
            telegram_id=request.telegram_id,
            expires_at=request.expires_at,
            access_tier=request.access_tier,
            device_limit=request.device_limit,
            labels=request.labels,
            idempotency_key=idempotency_key,
        )
        return _user_response(settings, user, raw_token)

    @admin.post("/subscriptions/device-usage")
    def device_usage(
        request: DeviceUsageRequest, session: Session = Depends(get_session)
    ) -> list[dict[str, Any]]:
        try:
            return service(session).device_usage(request.subscription_ids)
        except InvalidTransition as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @admin.get("/subscriptions/device-overages")
    def device_overages(
        session: Session = Depends(get_session),
    ) -> list[dict[str, Any]]:
        return service(session).device_overages()

    @admin.post("/subscriptions/{subscription_id}/devices/reset")
    def reset_subscription_devices(
        subscription_id: int, session: Session = Depends(get_session)
    ) -> dict[str, int]:
        try:
            return service(session).reset_subscription_devices(subscription_id)
        except Exception as exc:
            _raise_domain(exc)

    @admin.post("/subscriptions/{subscription_id}/reissue/prepare")
    def prepare_paid_reissue(
        subscription_id: int, session: Session = Depends(get_session)
    ) -> dict[str, Any]:
        try:
            old, replacement, raw_token = service(session).prepare_paid_reissue(
                subscription_id
            )
        except Exception as exc:
            _raise_domain(exc)
        return {
            "old_subscription_id": old.id,
            "replacement_subscription_id": replacement.id,
            "replacement_url": _user_response(
                settings, replacement, raw_token
            ).subscription_url,
            "retire_at": old.replacement_retire_at,
            "expires_at": replacement.expires_at,
            "device_limit": replacement.device_limit,
            "access_tier": replacement.access_tier,
        }

    @admin.post("/subscriptions/{subscription_id}/reissue/activate")
    def activate_paid_reissue(
        subscription_id: int, session: Session = Depends(get_session)
    ) -> dict[str, Any]:
        current = session.get(Subscription, subscription_id)
        if current is None or current.replacement_subscription_id is None:
            raise HTTPException(status_code=404, detail="replacement not found")
        if current.replacement_retire_at is None:
            replacement = session.get(Subscription, current.replacement_subscription_id)
            if (
                replacement is None
                or not delivery_status(
                    session, service(session), settings, replacement
                )["ready"]
            ):
                raise HTTPException(status_code=409, detail="replacement not ready")
        try:
            old = service(session).activate_paid_reissue(subscription_id)
        except Exception as exc:
            _raise_domain(exc)
        return {
            "old_subscription_id": old.id,
            "replacement_subscription_id": old.replacement_subscription_id,
            "retire_at": old.replacement_retire_at,
        }

    @admin.post("/subscriptions/{subscription_id}/reissue/cancel")
    def cancel_paid_reissue(
        subscription_id: int, session: Session = Depends(get_session)
    ) -> dict[str, Any]:
        try:
            old = service(session).cancel_paid_reissue(subscription_id)
        except Exception as exc:
            _raise_domain(exc)
        return {"old_subscription_id": old.id, "status": "cancelled"}

    @admin.get("/users/by-telegram-id/{telegram_id}", response_model=UserResponse)
    def get_user_by_telegram_id(
        telegram_id: int, session: Session = Depends(get_session)
    ) -> UserResponse:
        try:
            return _user_response(
                settings, service(session).get_user_by_telegram_id(telegram_id)
            )
        except NotFound as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @admin.get("/users/{user_id}", response_model=UserResponse)
    @admin.get("/subscriptions/{user_id}", response_model=UserResponse)
    def get_user(user_id: int, session: Session = Depends(get_session)) -> UserResponse:
        user = session.get(Subscription, user_id)
        if user is None:
            raise HTTPException(status_code=404, detail="user not found")
        return _user_response(settings, user)

    @admin.post("/subscriptions/{user_id}/delivery-check")
    def check_delivery(user_id: int, session: Session = Depends(get_session)) -> dict:
        user = session.get(Subscription, user_id)
        if user is None:
            raise HTTPException(status_code=404, detail="subscription not found")
        return delivery_status(session, service(session), settings, user)

    @admin.post("/users/{user_id}/suspend", response_model=UserResponse)
    @admin.post("/subscriptions/{user_id}/suspend", response_model=UserResponse)
    def suspend_user(
        user_id: int, session: Session = Depends(get_session)
    ) -> UserResponse:
        try:
            return _user_response(settings, service(session).suspend_user(user_id))
        except Exception as exc:
            _raise_domain(exc)

    @admin.post("/users/{user_id}/enable", response_model=UserResponse)
    @admin.post("/subscriptions/{user_id}/enable", response_model=UserResponse)
    def enable_user(
        user_id: int, session: Session = Depends(get_session)
    ) -> UserResponse:
        try:
            return _user_response(settings, service(session).enable_user(user_id))
        except Exception as exc:
            _raise_domain(exc)

    @admin.post("/subscriptions/{user_id}/unblock-devices", response_model=UserResponse)
    def unblock_devices(
        user_id: int,
        request: UnblockDevicesRequest,
        session: Session = Depends(get_session),
    ) -> UserResponse:
        try:
            return _user_response(
                settings,
                service(session).unblock_devices(
                    user_id, reset_devices=request.reset_devices
                ),
            )
        except Exception as exc:
            _raise_domain(exc)

    @admin.post("/users/{user_id}/refresh-configs", response_model=UserResponse)
    @admin.post("/subscriptions/{user_id}/refresh-configs", response_model=UserResponse)
    def refresh_user_configs(
        user_id: int, session: Session = Depends(get_session)
    ) -> UserResponse:
        try:
            return _user_response(
                settings, service(session).refresh_user_configs(user_id)
            )
        except Exception as exc:
            _raise_domain(exc)

    @admin.post(
        "/maintenance/refresh-active-configs",
        response_model=BulkRefreshResponse,
    )
    def refresh_active_user_configs(
        session: Session = Depends(get_session),
    ) -> BulkRefreshResponse:
        queued_users = service(session).refresh_active_user_configs()
        return BulkRefreshResponse(queued_users=queued_users)

    @admin.post(
        "/maintenance/refresh-jobs",
        response_model=RefreshJobResponse,
        status_code=202,
    )
    def start_refresh_job(
        request: CreateRefreshJobRequest,
        session: Session = Depends(get_session),
    ) -> RefreshJobResponse:
        try:
            job = create_refresh_job(
                session,
                scope=request.scope,
                actor_telegram_id=request.actor_telegram_id,
                admin_telegram_ids=request.admin_telegram_ids,
            )
        except Exception as exc:
            _raise_domain(exc)
        return _refresh_job_response(job)

    @admin.get("/maintenance/refresh-jobs/{job_id}", response_model=RefreshJobResponse)
    def refresh_job_status(
        job_id: int, session: Session = Depends(get_session)
    ) -> RefreshJobResponse:
        try:
            return _refresh_job_response(get_refresh_job(session, job_id))
        except Exception as exc:
            _raise_domain(exc)

    @admin.put("/users/{user_id}/entitlement", response_model=UserResponse)
    @admin.put("/subscriptions/{user_id}/entitlement", response_model=UserResponse)
    def set_entitlement(
        user_id: int,
        request: SetEntitlementRequest,
        session: Session = Depends(get_session),
    ) -> UserResponse:
        try:
            user = service(session).set_entitlement(
                user_id,
                expires_at=request.expires_at,
                access_tier=request.access_tier,
                labels=request.labels,
            )
            return _user_response(settings, user)
        except Exception as exc:
            _raise_domain(exc)

    @router.get("/subscriptions/{raw_token}")
    @router.get("/subscription/{raw_token}")
    def subscription(
        raw_token: str,
        session: Session = Depends(get_session),
        hwid: str | None = Header(default=None, alias="X-HWID"),
    ) -> Response:
        core_service = service(session)
        decision = core_service.authorize_device(token_hash(raw_token), hwid)
        if decision != "allowed":
            raise HTTPException(
                status_code=_admission_status(decision),
                detail=decision,
                headers={"Cache-Control": "no-store"},
            )
        try:
            user = core_service.subscription_user(raw_token)
        except InvalidTransition as exc:
            raise HTTPException(status_code=410, detail=str(exc)) from exc
        except NotFound as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        snapshot = render_subscription(core_service, settings, user)
        return Response(
            content=snapshot.content,
            headers=snapshot.headers,
        )

    @router.get("/control/v1/nodes/{node_id}/desired-state")
    def desired_state(
        node_id: str,
        session: Session = Depends(get_session),
        trusted_node_id: str | None = Header(
            default=None, alias=settings.trusted_node_header
        ),
    ) -> Response:
        if trusted_node_id != node_id:
            raise HTTPException(status_code=403, detail="node identity mismatch")
        try:
            snapshot = service(session).desired_state(node_id)
        except NotFound as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        canonical = json.dumps(snapshot, sort_keys=True, separators=(",", ":"))
        digest = hashlib.sha256(canonical.encode()).hexdigest()
        return Response(
            content=canonical,
            media_type="application/json",
            headers={
                "ETag": f'"sha256:{digest}"',
                "Cache-Control": "private, no-store",
            },
        )

    def process_node_message(
        node_id: str,
        message: dict[str, Any],
        payload: dict[str, Any],
        result_ack_enabled: bool = False,
    ) -> dict[str, Any] | None:
        message_type = message.get("type")
        with session_factory() as session:
            core = service(session)
            if message_type == "capability_report":
                core.update_capabilities(node_id, payload)
            elif message_type in {"heartbeat", "version_report"}:
                core.update_node_report(node_id, str(message_type), payload)
            elif message_type == "traffic_report":
                core.update_traffic_report(node_id, payload)
            elif message_type == "command_ack":
                core.accept_command_ack(node_id, payload)
            elif message_type == "command_result":
                command = core.apply_command_result(node_id, payload)
                if result_ack_enabled:
                    return envelope(
                        node_id=int(node_id),
                        message_type="result_ack",
                        correlation_id=str(message.get("message_id")),
                        payload={
                            "result_message_id": str(message.get("message_id")),
                            "command_id": command.id,
                        },
                    )
            elif message_type == "resync_request":
                snapshot = core.desired_state(node_id)
                canonical = json.dumps(snapshot, sort_keys=True, separators=(",", ":"))
                return envelope(
                    node_id=int(node_id),
                    message_type="resync_required",
                    correlation_id=str(message.get("message_id")),
                    payload={
                        "mode": "full",
                        "desired_revision": snapshot["desired_revision"],
                        "snapshot_url": (
                            f"{settings.public_url}/control/v1/nodes/"
                            f"{node_id}/desired-state"
                        ),
                        "snapshot_hash": (
                            "sha256:" + hashlib.sha256(canonical.encode()).hexdigest()
                        ),
                        "expires_at": timestamp(_now() + timedelta(minutes=5)),
                    },
                )
            elif message_type == "subscription.access_request":
                node = session.get(Node, int(node_id))
                if (
                    not settings.subscription_replica_node_name
                    or node is None
                    or node.name != settings.subscription_replica_node_name
                ):
                    return _error(node_id, message, "MESSAGE_REJECTED")
                decision = core.authorize_device(
                    str(payload.get("token_hash", "")),
                    payload.get("hwid")
                    if isinstance(payload.get("hwid"), str)
                    else None,
                )
                return envelope(
                    node_id=int(node_id),
                    message_type="subscription.access_result",
                    correlation_id=str(message.get("message_id")),
                    payload={"decision": decision},
                )
            else:
                return _error(node_id, message, "UNSUPPORTED_MESSAGE_TYPE")
        return None

    @router.websocket("/control/v1/stream")
    async def control_stream(websocket: WebSocket) -> None:
        previous_work: asyncio.Task[None] | None = None
        node_id = websocket.headers.get(settings.trusted_node_header)
        if node_id is None:
            await websocket.close(code=1008, reason="verified node identity required")
            return
        if not await asyncio.to_thread(node_is_active, node_id):
            await websocket.close(code=1008, reason="node is not active")
            return
        await websocket.accept()
        try:
            hello = await websocket.receive_json()
            if hello.get("type") != "hello" or str(hello.get("node_id")) != node_id:
                await websocket.close(
                    code=1002, reason="first message must be matching hello"
                )
                return
            supported = hello.get("payload", {}).get("supported_api_versions", [])
            if "1.0" not in supported:
                await websocket.close(code=1002, reason="incompatible control API")
                return
            result_ack_enabled = "result_ack.v1" in hello.get("payload", {}).get(
                "features", []
            )
            desired_revision = await asyncio.to_thread(
                set_node_connection, node_id, True
            )
            if desired_revision is None:
                return
            await gateway.connect(node_id, websocket)
            node_revision = int(
                hello.get("payload", {}).get("last_applied_revision", 0)
            )
            await websocket.send_json(
                envelope(
                    node_id=int(node_id),
                    message_type="hello_ack",
                    correlation_id=str(hello.get("message_id")),
                    payload={
                        "connection_id": str(uuid.uuid4()),
                        "selected_api_version": "1.0",
                        "enabled_features": [
                            "commands.v1",
                            "desired_state.full",
                            "traffic.absolute.v1",
                        ]
                        + (["result_ack.v1"] if result_ack_enabled else []),
                        "heartbeat_interval_seconds": (
                            settings.heartbeat_interval_seconds
                        ),
                        "offline_after_seconds": settings.offline_after_seconds,
                        "core_desired_revision": desired_revision,
                        "sync_action": "in_sync"
                        if node_revision == desired_revision
                        else "full_snapshot",
                    },
                )
            )
            await dispatcher.dispatch_node(node_id)

            async def process_ordered(
                prior: asyncio.Task[None] | None,
                ordered_message: dict[str, Any],
                ordered_payload: dict[str, Any],
            ) -> None:
                if prior is not None:
                    try:
                        await prior
                    except Exception:
                        logger.exception("prior node message failed for %s", node_id)
                try:
                    response = await asyncio.to_thread(
                        process_node_message,
                        node_id,
                        ordered_message,
                        ordered_payload,
                        result_ack_enabled,
                    )
                    if response is not None:
                        await websocket.send_json(response)
                    if ordered_message.get("type") == "capability_report":
                        await dispatcher.dispatch_node(node_id)
                except (NotFound, InvalidTransition):
                    await websocket.send_json(
                        _error(node_id, ordered_message, "MESSAGE_REJECTED")
                    )

            while True:
                message = await websocket.receive_json()
                if str(message.get("node_id")) != node_id:
                    await websocket.send_json(
                        _error(node_id, message, "NODE_ID_MISMATCH")
                    )
                    continue
                message_type = message.get("type")
                payload = message.get("payload")
                if not isinstance(payload, dict):
                    await websocket.send_json(
                        _error(node_id, message, "VALIDATION_FAILED")
                    )
                    continue
                if message_type == "subscription.access_request":
                    try:
                        response = await asyncio.to_thread(
                            process_node_message,
                            node_id,
                            message,
                            payload,
                            result_ack_enabled,
                        )
                        if response is not None:
                            await websocket.send_json(response)
                            if response.get("payload", {}).get("decision") == "blocked":
                                await dispatcher.dispatch_connected()
                    except (NotFound, InvalidTransition):
                        await websocket.send_json(
                            _error(node_id, message, "MESSAGE_REJECTED")
                        )
                else:
                    if previous_work is not None and previous_work.done():
                        try:
                            previous_work.result()
                        except Exception:
                            logger.exception(
                                "prior node message failed for %s", node_id
                            )
                        previous_work = None
                    previous_work = asyncio.create_task(
                        process_ordered(previous_work, message, payload)
                    )
        except WebSocketDisconnect:
            pass
        except RuntimeError as exc:
            if exc.__class__.__name__ != "WebSocketDisconnected":
                raise
        finally:
            if previous_work is not None:
                try:
                    await previous_work
                except Exception:
                    logger.exception("node message processing failed for %s", node_id)
            if await gateway.disconnect(node_id, websocket):
                await asyncio.to_thread(set_node_connection, node_id, False)

    router.include_router(admin)
    router.include_router(family)
    return router


def _user_response(
    settings: Settings, user: Subscription, raw_token: str | None = None
) -> UserResponse:
    token_fragment = raw_token if raw_token is not None else "<stable-token-redacted>"
    return UserResponse(
        account_id=user.user_id,
        subscription_id=user.id,
        user_id=user.id,
        status=user.status,
        generation=user.generation,
        access_tier=user.access_tier,
        expires_at=user.expires_at,
        device_blocked_at=user.device_blocked_at,
        device_count=len(user.devices),
        device_limit=user.device_limit,
        device_limit_exceeded_at=user.device_limit_exceeded_at,
        subscription_url=(
            f"{settings.subscription_public_url.rstrip('/')}/subscription/{token_fragment}"
            if settings.subscription_public_url
            else f"{settings.public_url}/subscriptions/{token_fragment}"
        ),
        subscription_token=raw_token,
    )


def _refresh_job_response(job) -> RefreshJobResponse:
    return RefreshJobResponse(
        job_id=job.id,
        scope=job.scope,
        status=job.status,
        total=len(job.target_subscription_ids),
        processed=job.next_index,
        skipped=job.skipped,
        node_commands_total=len(job.command_ids),
        node_commands_succeeded=job.node_succeeded,
        replica_confirmed=len(job.replica_confirmed_ids),
        failure_reason=job.failure_reason,
    )


def _raise_domain(exc: Exception) -> None:
    if isinstance(exc, NotFound):
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    if isinstance(exc, InvalidTransition):
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    raise exc


def _error(node_id: str, message: dict[str, Any], code: str) -> dict[str, Any]:
    return envelope(
        node_id=int(node_id),
        message_type="error",
        correlation_id=str(message.get("message_id", "unknown")),
        payload={
            "error": {
                "code": code,
                "message": "control message rejected",
                "retryable": False,
                "details": {},
                "causes": [],
            },
            "failed_message_id": message.get("message_id"),
        },
    )


def _now():
    from .models import utcnow

    return utcnow()


def _admission_status(decision: str) -> int:
    return {
        "hwid_required": 428,
        "not_found": 404,
        "gone": 410,
        "blocked": 423,
        "inactive": 403,
        "device_limit_reached": 403,
    }.get(decision, 503)

from __future__ import annotations

import hashlib
import json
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
from sqlalchemy import select

from .config import Settings
from .crypto import ConfigCipher
from .dispatcher import CommandDispatcher
from .enrollment import EnrollmentAuthority
from .gateway import NodeGateway
from .messages import envelope, timestamp
from .models import Node, Subscription
from .schemas import (
    BulkRefreshResponse,
    CertificateRotationRequest,
    CreateNodeRequest,
    CreateUserRequest,
    EnrollmentRequest,
    EnrollmentTokenRequest,
    EnrollmentTokenResponse,
    NodeResponse,
    SetEntitlementRequest,
    UserResponse,
)
from .services import CoreService, InvalidTransition, NotFound
from .subscription_presentation import (
    build_happ_routing_link,
    happ_headers,
    render_happ_contents,
)


def build_router(
    *,
    settings: Settings,
    session_factory: sessionmaker[Session],
    gateway: NodeGateway,
    dispatcher: CommandDispatcher,
    config_cipher: ConfigCipher,
) -> APIRouter:
    router = APIRouter()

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

    def get_session() -> Iterator[Session]:
        with session_factory() as session:
            yield session

    def service(session: Session) -> CoreService:
        return CoreService(
            session,
            public_url=settings.public_url,
            config_cipher=config_cipher,
            command_deadline_seconds=settings.command_deadline_seconds,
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
        core_service = service(session)
        user, raw_token = core_service.create_user(
            telegram_id=request.telegram_id,
            expires_at=request.expires_at,
            access_tier=request.access_tier,
            labels=request.labels,
            idempotency_key=idempotency_key,
        )
        _replicate_subscription(settings, core_service, user, raw_token)
        session.commit()
        return _user_response(settings, user, raw_token)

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

    @admin.post("/users/{user_id}/suspend", response_model=UserResponse)
    @admin.post("/subscriptions/{user_id}/suspend", response_model=UserResponse)
    def suspend_user(
        user_id: int, session: Session = Depends(get_session)
    ) -> UserResponse:
        try:
            core_service = service(session)
            user = core_service.suspend_user(user_id)
            _replicate_subscription(settings, core_service, user)
            session.commit()
            return _user_response(settings, user)
        except Exception as exc:
            _raise_domain(exc)

    @admin.post("/users/{user_id}/enable", response_model=UserResponse)
    @admin.post("/subscriptions/{user_id}/enable", response_model=UserResponse)
    def enable_user(
        user_id: int, session: Session = Depends(get_session)
    ) -> UserResponse:
        try:
            core_service = service(session)
            user = core_service.enable_user(user_id)
            _replicate_subscription(settings, core_service, user)
            session.commit()
            return _user_response(settings, user)
        except Exception as exc:
            _raise_domain(exc)

    @admin.post("/users/{user_id}/refresh-configs", response_model=UserResponse)
    @admin.post("/subscriptions/{user_id}/refresh-configs", response_model=UserResponse)
    def refresh_user_configs(
        user_id: int, session: Session = Depends(get_session)
    ) -> UserResponse:
        try:
            core_service = service(session)
            user = core_service.refresh_user_configs(user_id)
            _replicate_subscription(settings, core_service, user)
            session.commit()
            return _user_response(settings, user)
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

    @admin.put("/users/{user_id}/entitlement", response_model=UserResponse)
    @admin.put("/subscriptions/{user_id}/entitlement", response_model=UserResponse)
    def set_entitlement(
        user_id: int,
        request: SetEntitlementRequest,
        session: Session = Depends(get_session),
    ) -> UserResponse:
        try:
            core_service = service(session)
            user = core_service.set_entitlement(
                user_id,
                expires_at=request.expires_at,
                access_tier=request.access_tier,
                labels=request.labels,
            )
            _replicate_subscription(settings, core_service, user)
            session.commit()
            return _user_response(settings, user)
        except Exception as exc:
            _raise_domain(exc)

    @router.get("/subscription/{raw_token}")
    @router.get("/subscriptions/{raw_token}")
    def subscription(
        raw_token: str, session: Session = Depends(get_session)
    ) -> Response:
        try:
            user, entries = service(session).subscription_entries(raw_token)
        except InvalidTransition as exc:
            raise HTTPException(status_code=410, detail=str(exc)) from exc
        except NotFound as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        whitelist_profiles = frozenset(
            value.strip()
            for value in settings.subscription_whitelist_profiles.split(",")
            if value.strip()
        )
        contents = render_happ_contents(
            entries,
            country_flag=settings.subscription_country_flag,
            country_name=settings.subscription_country_name,
            whitelist_profiles=whitelist_profiles,
            node_countries=settings.subscription_node_countries,
        )
        routing_link = None
        if settings.subscription_routing_enabled:
            routing_link = build_happ_routing_link(
                profile_name=settings.subscription_routing_profile_name,
                geoip_url=settings.subscription_geoip_url,
                geosite_url=settings.subscription_geosite_url,
            )
        upload_bytes, download_bytes = service(session).user_traffic(user.id)
        return Response(
            content="\n".join(contents) + ("\n" if contents else ""),
            media_type="text/plain; charset=utf-8",
            headers=happ_headers(
                status=user.status,
                expires_at=user.expires_at,
                profile_title=settings.subscription_profile_title,
                update_interval_hours=settings.subscription_update_interval_hours,
                support_url=settings.subscription_support_url,
                web_page_url=settings.subscription_web_page_url,
                announcement=settings.subscription_announcement,
                routing_link=routing_link,
                upload_bytes=upload_bytes,
                download_bytes=download_bytes,
            ),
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

    @router.websocket("/control/v1/stream")
    async def control_stream(websocket: WebSocket) -> None:
        node_id = websocket.headers.get(settings.trusted_node_header)
        if node_id is None:
            await websocket.close(code=1008, reason="verified node identity required")
            return
        with session_factory() as session:
            node = session.get(Node, int(node_id))
            if node is None or node.status != "active":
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
            with session_factory() as session:
                node = session.get(Node, int(node_id))
                if node is None:
                    return
                node.connected = True
                node.last_seen = _now()
                desired_revision = node.desired_revision
                session.commit()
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
                        ],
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
                try:
                    with session_factory() as session:
                        core = service(session)
                        if message_type == "capability_report":
                            core.update_capabilities(node_id, payload)
                            if settings.subscription_replica_node_name:
                                replica_node = session.get(Node, int(node_id))
                                if (
                                    replica_node is not None
                                    and replica_node.name
                                    == settings.subscription_replica_node_name
                                ):
                                    _replicate_all_subscriptions(settings, core)
                        elif message_type in {"heartbeat", "version_report"}:
                            core.update_node_report(node_id, str(message_type), payload)
                        elif message_type == "traffic_report":
                            core.update_traffic_report(node_id, payload)
                        elif message_type == "command_ack":
                            core.accept_command_ack(node_id, payload)
                        elif message_type == "command_result":
                            command = core.apply_command_result(node_id, payload)
                            if (
                                command.command_type in {
                                    "user.upsert",
                                    "user.enable",
                                    "user.disable",
                                    "user.delete",
                                }
                                and command.subscription_id is not None
                            ):
                                user = session.get(Subscription, command.subscription_id)
                                if (
                                    user is not None
                                    and user.status == "deleted"
                                    and settings.subscription_replica_node_name
                                ):
                                    core.queue_subscription_delete(
                                        user,
                                        node_name=settings.subscription_replica_node_name or "",
                                        token=core.raw_token_for_user(user),
                                    )
                                    session.commit()
                                elif user is not None:
                                    _replicate_subscription(settings, core, user)
                                    session.commit()
                        elif message_type == "resync_request":
                            snapshot = core.desired_state(node_id)
                            canonical = json.dumps(
                                snapshot, sort_keys=True, separators=(",", ":")
                            )
                            await websocket.send_json(
                                envelope(
                                    node_id=int(node_id),
                                    message_type="resync_required",
                                    correlation_id=str(message.get("message_id")),
                                    payload={
                                        "mode": "full",
                                        "desired_revision": snapshot[
                                            "desired_revision"
                                        ],
                                        "snapshot_url": (
                                            f"{settings.public_url}/control/v1/nodes/"
                                            f"{node_id}/desired-state"
                                        ),
                                        "snapshot_hash": (
                                            "sha256:"
                                            + hashlib.sha256(
                                                canonical.encode()
                                            ).hexdigest()
                                        ),
                                        "expires_at": timestamp(
                                            _now() + timedelta(minutes=5)
                                        ),
                                    },
                                )
                            )
                        else:
                            await websocket.send_json(
                                _error(node_id, message, "UNSUPPORTED_MESSAGE_TYPE")
                            )
                    if message_type == "capability_report":
                        await dispatcher.dispatch_node(node_id)
                except (NotFound, InvalidTransition):
                    await websocket.send_json(
                        _error(node_id, message, "MESSAGE_REJECTED")
                    )
        except WebSocketDisconnect:
            pass
        finally:
            await gateway.disconnect(node_id, websocket)
            with session_factory() as session:
                node = session.get(Node, int(node_id))
                if node is not None:
                    node.connected = False
                    session.commit()

    router.include_router(admin)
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
        subscription_url=(settings.subscription_public_url or settings.public_url).rstrip(
            "/"
        ) + f"/subscription/{token_fragment}",
        subscription_token=raw_token,
    )


def _replicate_subscription(
    settings: Settings,
    core_service: CoreService,
    user: Subscription,
    raw_token: str | None = None,
) -> None:
    node_name = settings.subscription_replica_node_name
    if not node_name:
        return
    try:
        token = raw_token or core_service.raw_token_for_user(user)
    except NotFound:
        return
    entries = core_service.subscription_entries(token)[1]
    whitelist_profiles = frozenset(
        value.strip()
        for value in settings.subscription_whitelist_profiles.split(",")
        if value.strip()
    )
    contents = render_happ_contents(
        entries,
        country_flag=settings.subscription_country_flag,
        country_name=settings.subscription_country_name,
        whitelist_profiles=whitelist_profiles,
        node_countries=settings.subscription_node_countries,
    )
    routing_link = None
    if settings.subscription_routing_enabled:
        routing_link = build_happ_routing_link(
            profile_name=settings.subscription_routing_profile_name,
            geoip_url=settings.subscription_geoip_url,
            geosite_url=settings.subscription_geosite_url,
        )
    upload_bytes, download_bytes = core_service.user_traffic(user.id)
    headers = happ_headers(
        status=user.status,
        expires_at=user.expires_at,
        profile_title=settings.subscription_profile_title,
        update_interval_hours=settings.subscription_update_interval_hours,
        support_url=settings.subscription_support_url,
        web_page_url=settings.subscription_web_page_url,
        announcement=settings.subscription_announcement,
        routing_link=routing_link,
        upload_bytes=upload_bytes,
        download_bytes=download_bytes,
    )
    core_service.queue_subscription_replica(
        user,
        node_name=node_name,
        token=token,
        content="\n".join(contents) + ("\n" if contents else ""),
        headers=headers,
    )


def _replicate_all_subscriptions(settings: Settings, core_service: CoreService) -> None:
    users = core_service.session.scalars(
        select(Subscription).where(Subscription.status != "deleted")
    ).all()
    for user in users:
        _replicate_subscription(settings, core_service, user)
    core_service.session.commit()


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

"""
HTTP API агента (раздел 15 ТЗ):

  POST   /users
  GET    /users/{uuid}
  DELETE /users/{uuid}
  POST   /users/{uuid}/enable
  POST   /users/{uuid}/disable
  GET    /users/{uuid}/config
  GET    /health
  GET    /info

Все эндпоинты, кроме /health, требуют Authorization: Bearer <backend_token>.
"""

from __future__ import annotations

import asyncio
import logging
import uuid as uuid_module
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, HTTPException, status
from pydantic import BaseModel, field_validator

from .auth import verify_backend_token
from .backend_client import BackendClient
from .config import Settings
from .uri_builder import UnsupportedNetworkError, build_client_uri
from .xui_client import XUIAPIError, XUIClient, XUIConnectionError, XUINotFoundError

logger = logging.getLogger("vpn_agent.api")


# ---------------------------------------------------------------------------
# Pydantic-модели запросов/ответов
# ---------------------------------------------------------------------------


class CreateUserRequest(BaseModel):
    uuid: str

    @field_validator("uuid")
    @classmethod
    def _validate_uuid(cls, value: str) -> str:
        try:
            uuid_module.UUID(value)
        except ValueError as exc:
            raise ValueError("uuid должен быть валидным UUID") from exc
        return value


class UserResponse(BaseModel):
    success: bool = True
    uuid: str
    config: str


class UserInfoResponse(BaseModel):
    success: bool = True
    uuid: str
    email: str | None = None
    enabled: bool


class SimpleStatusResponse(BaseModel):
    success: bool = True
    uuid: str


class ErrorResponse(BaseModel):
    success: bool = False
    error: str


class HealthResponse(BaseModel):
    status: str = "ok"


class InfoResponse(BaseModel):
    agent_id: str
    type: str
    inbound_id: int
    protocol: str
    network: str
    security: str


class TrafficSample(BaseModel):
    uuid: str
    upload_bytes: int
    download_bytes: int


class TrafficResponse(BaseModel):
    success: bool = True
    samples: list[TrafficSample]


# ---------------------------------------------------------------------------
# Приложение
# ---------------------------------------------------------------------------


def create_app(settings: Settings, xui: XUIClient) -> FastAPI:
    backend = None
    if settings.heartbeat.enabled:
        backend = BackendClient(
            base_url=settings.backend.url,
            token=settings.backend_token,
            path=settings.heartbeat.path,
        )

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        if backend is None:
            logger.info("legacy heartbeat disabled; Node Agent owns node liveness")
            yield
            return

        await asyncio.to_thread(backend.report_ready, settings.agent.id)
        logger.info("agent %s reported ready", settings.agent.id)

        stop_event = asyncio.Event()

        async def heartbeat_loop() -> None:
            while not stop_event.is_set():
                try:
                    await asyncio.wait_for(
                        stop_event.wait(), timeout=settings.heartbeat.interval_seconds
                    )
                except TimeoutError:
                    await asyncio.to_thread(backend.heartbeat, settings.agent.id)

        task = asyncio.create_task(heartbeat_loop())
        try:
            yield
        finally:
            stop_event.set()
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass

    app = FastAPI(title=f"vpn-agent ({settings.agent_type})", lifespan=lifespan)
    app.state.settings = settings
    app.state.xui = xui

    def _map_xui_error(exc: XUIAPIError) -> HTTPException:
        if isinstance(exc, XUINotFoundError):
            return HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc))
        return HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc))

    # -- /health, /info -----------------------------------------------------

    @app.get("/health", response_model=HealthResponse)
    async def health() -> HealthResponse:
        return HealthResponse()

    @app.get(
        "/info",
        response_model=InfoResponse,
        dependencies=[Depends(verify_backend_token)],
    )
    async def info() -> InfoResponse:
        inbound = settings.inbound
        return InfoResponse(
            agent_id=settings.agent.id,
            type=settings.agent_type,
            inbound_id=inbound.id,
            protocol=inbound.protocol,
            network=inbound.network,
            security=inbound.security,
        )

    @app.get(
        "/traffic",
        response_model=TrafficResponse,
        dependencies=[Depends(verify_backend_token)],
    )
    async def traffic() -> TrafficResponse:
        try:
            samples = await asyncio.to_thread(
                xui.list_client_traffic, settings.inbound.id
            )
        except XUIConnectionError as exc:
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc)
            ) from exc
        except XUIAPIError as exc:
            raise _map_xui_error(exc) from exc
        return TrafficResponse(samples=[TrafficSample(**item) for item in samples])

    # -- /users ---------------------------------------------------------------

    @app.post(
        "/users",
        response_model=UserResponse,
        dependencies=[Depends(verify_backend_token)],
    )
    async def create_user(req: CreateUserRequest) -> UserResponse:
        inbound = settings.inbound
        try:
            existing = await asyncio.to_thread(xui.find_client, inbound.id, req.uuid)
            if existing is None:
                flow = inbound.client.flow if inbound.client is not None else None
                await asyncio.to_thread(
                    xui.add_client,
                    inbound.id,
                    req.uuid,
                    flow=flow,
                )
            elif not bool(existing.get("enable", True)):
                await asyncio.to_thread(
                    xui.set_client_enabled,
                    inbound.id,
                    req.uuid,
                    True,
                )
            # POST /users идемпотентен (раздел 15 ТЗ): если клиент уже
            # существовал, второго не создаём, но upsert должен восстановить
            # доступ после suspend, прежде чем отдавать его конфиг.
        except XUIConnectionError as exc:
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc)
            ) from exc
        except XUIAPIError as exc:
            raise _map_xui_error(exc) from exc

        config = build_client_uri(req.uuid, settings.agent.id, inbound)
        return UserResponse(uuid=req.uuid, config=config)

    @app.get(
        "/users/{uuid}",
        response_model=UserInfoResponse,
        dependencies=[Depends(verify_backend_token)],
    )
    async def get_user(uuid: str) -> UserInfoResponse:
        inbound = settings.inbound
        try:
            client = await asyncio.to_thread(xui.find_client, inbound.id, uuid)
        except XUIConnectionError as exc:
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc)
            ) from exc
        except XUIAPIError as exc:
            raise _map_xui_error(exc) from exc

        if client is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND, detail=f"user {uuid} not found"
            )

        return UserInfoResponse(
            uuid=uuid,
            email=client.get("email"),
            enabled=bool(client.get("enable", True)),
        )

    @app.delete(
        "/users/{uuid}",
        response_model=SimpleStatusResponse,
        dependencies=[Depends(verify_backend_token)],
    )
    async def delete_user(uuid: str) -> SimpleStatusResponse:
        inbound = settings.inbound
        try:
            await asyncio.to_thread(xui.delete_client, inbound.id, uuid)
        except XUIConnectionError as exc:
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc)
            ) from exc
        except XUIAPIError as exc:
            raise _map_xui_error(exc) from exc
        return SimpleStatusResponse(uuid=uuid)

    @app.post(
        "/users/{uuid}/enable",
        response_model=SimpleStatusResponse,
        dependencies=[Depends(verify_backend_token)],
    )
    async def enable_user(uuid: str) -> SimpleStatusResponse:
        return await _set_enabled(uuid, True)

    @app.post(
        "/users/{uuid}/disable",
        response_model=SimpleStatusResponse,
        dependencies=[Depends(verify_backend_token)],
    )
    async def disable_user(uuid: str) -> SimpleStatusResponse:
        return await _set_enabled(uuid, False)

    async def _set_enabled(uuid: str, enabled: bool) -> SimpleStatusResponse:
        inbound = settings.inbound
        try:
            await asyncio.to_thread(xui.set_client_enabled, inbound.id, uuid, enabled)
        except XUIConnectionError as exc:
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc)
            ) from exc
        except XUIAPIError as exc:
            raise _map_xui_error(exc) from exc
        return SimpleStatusResponse(uuid=uuid)

    @app.get(
        "/users/{uuid}/config",
        response_model=UserResponse,
        dependencies=[Depends(verify_backend_token)],
    )
    async def get_user_config(uuid: str) -> UserResponse:
        # Раздел 16 ТЗ: конфиг всегда генерируется заново из текущего
        # inbound.yml, а не берётся из какого-либо кэша/сохранённой строки.
        inbound = settings.inbound
        try:
            client = await asyncio.to_thread(xui.find_client, inbound.id, uuid)
        except XUIConnectionError as exc:
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc)
            ) from exc
        except XUIAPIError as exc:
            raise _map_xui_error(exc) from exc

        if client is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND, detail=f"user {uuid} not found"
            )

        try:
            config = build_client_uri(uuid, settings.agent.id, inbound)
        except UnsupportedNetworkError as exc:
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=str(exc)
            ) from exc

        return UserResponse(uuid=uuid, config=config)

    return app

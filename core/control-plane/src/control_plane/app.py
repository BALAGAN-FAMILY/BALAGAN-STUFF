from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from sqlalchemy.engine import Engine

from .api import build_router
from .config import Settings, get_settings
from .crypto import ConfigCipher, ConfigCipherError
from .database import Base, create_database_engine, create_session_factory
from .dispatcher import CommandDispatcher
from .gateway import NodeGateway
from .workers import worker_loop


def create_app(
    settings: Settings | None = None,
    *,
    engine: Engine | None = None,
    create_schema: bool = False,
) -> FastAPI:
    config = settings or get_settings()
    database_engine = engine or create_database_engine(config.database_url)
    if create_schema:
        Base.metadata.create_all(database_engine)
    session_factory = create_session_factory(database_engine)
    encryption_key = config.client_config_fernet_key
    if encryption_key is None:
        raise ConfigCipherError("BALAGAN_CORE_CLIENT_CONFIG_FERNET_KEY is required")
    config_cipher = ConfigCipher(encryption_key.get_secret_value())
    gateway = NodeGateway()
    dispatcher = CommandDispatcher(session_factory, gateway)

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        stop_event = asyncio.Event()
        task: asyncio.Task[None] | None = None
        if config.background_workers:
            task = asyncio.create_task(
                worker_loop(
                    stop_event=stop_event,
                    dispatcher=dispatcher,
                    session_factory=session_factory,
                    public_url=config.public_url,
                    command_deadline_seconds=config.command_deadline_seconds,
                    reconcile_interval_seconds=config.reconcile_interval_seconds,
                    entitlement_scan_interval_seconds=(
                        config.entitlement_scan_interval_seconds
                    ),
                    config_cipher=config_cipher,
                    offline_after_seconds=config.offline_after_seconds,
                    replica_settings=config,
                    replica_command_retention_days=config.replica_command_retention_days,
                )
            )
        yield
        stop_event.set()
        if task is not None:
            await task

    app = FastAPI(title="BALAGAN Core", version="0.1.0", lifespan=lifespan)

    @app.middleware("http")
    async def rotation_no_store(request, call_next):
        response = await call_next(request)
        if request.url.path.startswith("/api/v1/family/node-rotations"):
            response.headers["Cache-Control"] = "no-store"
        return response

    app.state.settings = config
    app.state.engine = database_engine
    app.state.session_factory = session_factory
    app.state.gateway = gateway
    app.state.dispatcher = dispatcher
    app.include_router(
        build_router(
            settings=config,
            session_factory=session_factory,
            gateway=gateway,
            dispatcher=dispatcher,
            config_cipher=config_cipher,
        )
    )
    return app

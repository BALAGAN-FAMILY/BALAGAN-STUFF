from __future__ import annotations

import asyncio
import json
import logging
import random
import ssl
from collections.abc import AsyncIterator, Callable
from contextlib import AbstractAsyncContextManager
from pathlib import Path
from typing import Any, Protocol
from urllib.parse import urlparse, urlunparse

from websockets.asyncio.client import connect
from websockets.exceptions import WebSocketException

from .journal import CommandJournal
from .messages import envelope
from .service import NodeAgentService


class WebSocket(Protocol):
    async def send(self, message: str) -> None: ...

    async def recv(self) -> str: ...

    def __aiter__(self) -> AsyncIterator[str]: ...


ConnectionFactory = Callable[..., AbstractAsyncContextManager[WebSocket]]


class ControlProtocolError(RuntimeError):
    pass


logger = logging.getLogger("node_agent.control")


class ControlClient:
    def __init__(
        self,
        core_url: str,
        service: NodeAgentService,
        journal: CommandJournal,
        ssl_context: ssl.SSLContext | None,
        heartbeat_interval_seconds: int = 20,
        connection_factory: ConnectionFactory | None = None,
    ) -> None:
        self.stream_url = _stream_url(core_url)
        self.service = service
        self.journal = journal
        self.ssl_context = ssl_context
        self.heartbeat_interval_seconds = heartbeat_interval_seconds
        self.connection_factory = connection_factory or connect
        self._websocket: WebSocket | None = None
        self._pending_access: dict[str, asyncio.Future[str]] = {}

    async def authorize_subscription(self, token_digest: str, hwid: str) -> str:
        websocket = self._websocket
        if websocket is None:
            return "unavailable"
        request = envelope(
            node_id=self.service.node_id,
            message_type="subscription.access_request",
            payload={"token_hash": token_digest, "hwid": hwid},
        )
        future: asyncio.Future[str] = asyncio.get_running_loop().create_future()
        self._pending_access[request["message_id"]] = future
        try:
            await _send(websocket, request)
            return await asyncio.wait_for(future, timeout=4)
        except (OSError, TimeoutError, WebSocketException):
            return "unavailable"
        finally:
            self._pending_access.pop(request["message_id"], None)

    async def local_auth_handler(
        self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        decision = "unavailable"
        try:
            raw = await asyncio.wait_for(reader.readline(), timeout=2)
            if len(raw) <= 1024:
                request = json.loads(raw)
                if isinstance(request, dict):
                    digest = request.get("token_hash")
                    hwid = request.get("hwid")
                    if (
                        isinstance(digest, str)
                        and len(digest) == 64
                        and isinstance(hwid, str)
                        and 0 < len(hwid) <= 256
                    ):
                        decision = await self.authorize_subscription(digest, hwid)
        except (ValueError, TimeoutError):
            pass
        finally:
            writer.write(json.dumps({"decision": decision}).encode() + b"\n")
            try:
                await writer.drain()
            finally:
                writer.close()
                await writer.wait_closed()

    async def run_once(self, stop_event: asyncio.Event) -> None:
        async with self.connection_factory(
            self.stream_url,
            ssl=self.ssl_context,
            max_size=1_048_576,
            ping_interval=30,
            ping_timeout=60,
        ) as websocket:
            await _send(websocket, self.service.hello())
            hello_ack = _decode(await websocket.recv())
            if hello_ack.get("type") != "hello_ack":
                raise ControlProtocolError("first Core message must be hello_ack")
            self._remember_core_message(hello_ack)
            result_ack_enabled = "result_ack.v1" in hello_ack.get("payload", {}).get(
                "enabled_features", []
            )
            self._websocket = websocket
            command_queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue()
            command_task = asyncio.create_task(
                self._command_loop(websocket, command_queue, result_ack_enabled)
            )
            receive_task = asyncio.create_task(
                self._receive_loop(
                    websocket, stop_event, command_queue, command_task,
                    result_ack_enabled,
                )
            )
            capability_task = asyncio.create_task(self.service.capability_report())
            heartbeat_task: asyncio.Task[None] | None = None
            try:
                done, _ = await asyncio.wait(
                    {capability_task, receive_task},
                    return_when=asyncio.FIRST_COMPLETED,
                )
                if receive_task in done:
                    await receive_task
                    return
                capability = capability_task.result()
                await _send(websocket, capability)
                await _send(websocket, self.service.version_report())
                await _send(websocket, await self.service.traffic_report())
                pending_results = (
                    self.journal.pending_outbound(limit=20, retry_after_seconds=0)
                    if result_ack_enabled
                    else self.journal.pending_outbound()
                )
                for pending in pending_results:
                    await _send(websocket, pending)
                    if result_ack_enabled:
                        self.journal.mark_outbound_attempted(pending["message_id"])
                    else:
                        self.journal.mark_outbound_sent(pending["message_id"])
                heartbeat_task = asyncio.create_task(
                    self._heartbeat_loop(
                        websocket, stop_event, capability["payload"]["summary"],
                        result_ack_enabled,
                    )
                )
                await receive_task
            finally:
                self._websocket = None
                for future in self._pending_access.values():
                    if not future.done():
                        future.set_result("unavailable")
                command_task.cancel()
                receive_task.cancel()
                capability_task.cancel()
                if heartbeat_task is not None:
                    heartbeat_task.cancel()
                await asyncio.gather(
                    command_task,
                    receive_task,
                    capability_task,
                    *([heartbeat_task] if heartbeat_task is not None else []),
                    return_exceptions=True,
                )

    async def _receive_loop(
        self,
        websocket: WebSocket,
        stop_event: asyncio.Event,
        command_queue: asyncio.Queue[dict[str, Any]],
        command_task: asyncio.Task[None],
        result_ack_enabled: bool,
    ) -> None:
        iterator = websocket.__aiter__()
        while not stop_event.is_set():
            incoming_task = asyncio.create_task(anext(iterator))
            stop_task = asyncio.create_task(stop_event.wait())
            try:
                done, _ = await asyncio.wait(
                    {incoming_task, stop_task, command_task},
                    return_when=asyncio.FIRST_COMPLETED,
                )
                if command_task in done:
                    command_task.result()
                    raise ControlProtocolError("command worker stopped")
                if stop_task in done:
                    return
                try:
                    raw_message = incoming_task.result()
                except StopAsyncIteration:
                    await asyncio.wait_for(command_queue.join(), timeout=5)
                    return
                message = _decode(raw_message)
                self._remember_core_message(message)
                if message.get("type") in {"subscription.access_result", "error"}:
                    correlation = message.get("correlation_id")
                    future = self._pending_access.get(str(correlation))
                    if future is not None and not future.done():
                        decision = (
                            message.get("payload", {}).get("decision")
                            if message.get("type") == "subscription.access_result"
                            else "unavailable"
                        )
                        future.set_result(
                            decision if isinstance(decision, str) else "unavailable"
                        )
                elif message.get("type") == "command":
                    command_queue.put_nowait(message)
                elif message.get("type") == "result_ack" and result_ack_enabled:
                    payload = message.get("payload", {})
                    if isinstance(payload, dict):
                        result_message_id = payload.get("result_message_id")
                        command_id = payload.get("command_id")
                        if isinstance(result_message_id, str) and isinstance(
                            command_id, int
                        ):
                            self.journal.acknowledge_outbound_result(
                                result_message_id, command_id
                            )
                elif message.get("type") == "resync_required":
                    revision = message.get("payload", {}).get("desired_revision")
                    if isinstance(revision, int):
                        self.journal.set_metadata(
                            "resync_required_revision", str(revision)
                        )
                else:
                    error = envelope(
                        node_id=self.service.node_id,
                        message_type="error",
                        correlation_id=str(
                            message.get("correlation_id") or message.get("message_id")
                        ),
                        payload={
                            "error": {
                                "code": "UNSUPPORTED_MESSAGE_TYPE",
                                "message": f"unsupported Core message: {message.get('type')}",
                                "retryable": False,
                                "details": {},
                                "causes": [],
                            },
                            "failed_message_id": message.get("message_id"),
                        },
                    )
                    await _send(websocket, error)
            finally:
                if not incoming_task.done():
                    incoming_task.cancel()
                if not stop_task.done():
                    stop_task.cancel()
                await asyncio.gather(incoming_task, stop_task, return_exceptions=True)

    async def _command_loop(
        self,
        websocket: WebSocket,
        queue: asyncio.Queue[dict[str, Any]],
        result_ack_enabled: bool,
    ) -> None:
        while True:
            message = await queue.get()
            try:
                accepted = self.service.accept_command(message)
                await _send(websocket, accepted.ack)
                if not accepted.rejected and accepted.acceptance is not None:
                    result = await self.service.execute_command(
                        message, accepted.acceptance
                    )
                    self.journal.enqueue_outbound(result["message_id"], result)
                    await _send(websocket, result)
                    if result_ack_enabled:
                        self.journal.mark_outbound_attempted(result["message_id"])
                    else:
                        self.journal.mark_outbound_sent(result["message_id"])
            finally:
                queue.task_done()

    async def run_forever(
        self, stop_event: asyncio.Event, reconnect_max_seconds: int = 60
    ) -> None:
        attempt = 0
        while not stop_event.is_set():
            try:
                await self.run_once(stop_event)
                attempt = 0
            except asyncio.CancelledError:
                raise
            except (
                OSError,
                ssl.SSLError,
                TimeoutError,
                ControlProtocolError,
                WebSocketException,
            ) as exc:
                logger.warning(
                    "control stream disconnected (%s): %s",
                    type(exc).__name__,
                    exc,
                )
                attempt += 1
                maximum = min(reconnect_max_seconds, 2 ** min(attempt, 8))
                try:
                    await asyncio.wait_for(
                        stop_event.wait(), timeout=random.uniform(0, maximum)
                    )
                except TimeoutError:
                    continue

    async def _heartbeat_loop(
        self,
        websocket: WebSocket,
        stop_event: asyncio.Event,
        summary: dict[str, int],
        result_ack_enabled: bool,
    ) -> None:
        while not stop_event.is_set():
            try:
                await asyncio.wait_for(
                    stop_event.wait(), timeout=self.heartbeat_interval_seconds
                )
            except TimeoutError:
                await _send(websocket, self.service.heartbeat(summary))
                await _send(websocket, await self.service.traffic_report())
                pending_results = self.journal.pending_outbound(
                    limit=20, retry_after_seconds=120
                ) if result_ack_enabled else self.journal.pending_outbound()
                for pending in pending_results:
                    await _send(websocket, pending)
                    if result_ack_enabled:
                        self.journal.mark_outbound_attempted(pending["message_id"])
                    else:
                        self.journal.mark_outbound_sent(pending["message_id"])

    def _remember_core_message(self, message: dict[str, Any]) -> None:
        message_id = message.get("message_id")
        if isinstance(message_id, str):
            self.journal.set_metadata("last_core_message_id", message_id)


def build_ssl_context(
    certificate_path: Path, private_key_path: Path, ca_path: Path | None = None
) -> ssl.SSLContext:
    context = ssl.create_default_context()
    if ca_path is not None:
        context.load_verify_locations(cafile=str(ca_path))
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    context.load_cert_chain(
        certfile=str(certificate_path), keyfile=str(private_key_path)
    )
    return context


def _stream_url(core_url: str) -> str:
    parsed = urlparse(core_url)
    if parsed.scheme != "https" or not parsed.netloc:
        raise ValueError("Core URL must be absolute https")
    return urlunparse(("wss", parsed.netloc, "/control/v1/stream", "", "", ""))


def _decode(raw: str) -> dict[str, Any]:
    try:
        message = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise ControlProtocolError("Core sent invalid JSON") from exc
    if not isinstance(message, dict):
        raise ControlProtocolError("Core message must be an object")
    return message


async def _send(websocket: WebSocket, message: dict[str, Any]) -> None:
    await websocket.send(
        json.dumps(message, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    )

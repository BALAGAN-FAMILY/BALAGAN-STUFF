from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator
from pathlib import Path
from unittest.mock import Mock

import pytest

from node_agent.adapters import AdapterResult
from node_agent.control import ControlClient, _stream_url, build_ssl_context
from node_agent.journal import CommandJournal
from node_agent.service import NodeAgentService

NODE_ID = "10"


class FakeAdapter:
    def __init__(self, events: list[str], instance_id: str) -> None:
        self.events = events
        self.instance_id = instance_id

    async def health(self) -> dict:
        return {"status": "ok"}

    async def info(self) -> dict:
        return {"agent_version": "0.1.0"}

    async def traffic(self) -> list[dict]:
        return []

    async def execute(self, command_type: str, user_id: str) -> AdapterResult:
        self.events.append(f"effect:{self.instance_id}")
        return AdapterResult("applied", f"vless://{user_id}@{self.instance_id}.example")


class FakeWebSocket:
    def __init__(
        self, hello_ack: dict, incoming: list[dict], events: list[str]
    ) -> None:
        self.hello_ack = hello_ack
        self.incoming = incoming
        self.events = events
        self.sent: list[dict] = []

    async def send(self, message: str) -> None:
        decoded = json.loads(message)
        self.sent.append(decoded)
        self.events.append(f"send:{decoded['type']}")

    async def recv(self) -> str:
        return json.dumps(self.hello_ack)

    def __aiter__(self) -> AsyncIterator[str]:
        async def iterator():
            for message in self.incoming:
                yield json.dumps(message)

        return iterator()


class FakeConnection:
    def __init__(self, websocket: FakeWebSocket) -> None:
        self.websocket = websocket

    async def __aenter__(self) -> FakeWebSocket:
        return self.websocket

    async def __aexit__(self, *_args) -> None:
        return None


class BlockingWebSocket(FakeWebSocket):
    def __aiter__(self) -> AsyncIterator[str]:
        async def iterator():
            await asyncio.Event().wait()
            yield ""

        return iterator()


class AdmissionWebSocket(FakeWebSocket):
    def __init__(self, hello_ack: dict) -> None:
        super().__init__(hello_ack, [], [])
        self.queue: asyncio.Queue[dict] = asyncio.Queue()

    async def send(self, message: str) -> None:
        await super().send(message)
        request = json.loads(message)
        if request["type"] == "subscription.access_request":
            await self.queue.put(
                {
                    "type": "subscription.access_result",
                    "message_id": "00000000-0000-4000-8000-000000000088",
                    "correlation_id": request["message_id"],
                    "payload": {"decision": "allowed"},
                }
            )

    def __aiter__(self) -> AsyncIterator[str]:
        async def iterator():
            while True:
                yield json.dumps(await self.queue.get())

        return iterator()


@pytest.mark.asyncio
async def test_subscription_admission_uses_live_wss_and_fails_closed(tmp_path) -> None:
    journal = CommandJournal(tmp_path / "journal.sqlite3")
    websocket = AdmissionWebSocket(
        {
            "type": "hello_ack",
            "message_id": "00000000-0000-4000-8000-000000000099",
            "payload": {},
        }
    )
    client = ControlClient(
        "https://core.example",
        NodeAgentService(NODE_ID, journal, []),
        journal,
        ssl_context=None,
        heartbeat_interval_seconds=3600,
        connection_factory=lambda *_args, **_kwargs: FakeConnection(websocket),
    )
    assert await client.authorize_subscription("a" * 64, "device") == "unavailable"
    stop = asyncio.Event()
    task = asyncio.create_task(client.run_once(stop))
    try:
        for _ in range(100):
            if client._websocket is not None:
                break
            await asyncio.sleep(0.01)
        assert client._websocket is not None
        assert await client.authorize_subscription("a" * 64, "device") == "allowed"
        request = next(
            message
            for message in websocket.sent
            if message["type"] == "subscription.access_request"
        )
        assert request["payload"] == {"token_hash": "a" * 64, "hwid": "device"}
    finally:
        stop.set()
        await task
        journal.close()
    assert await client.authorize_subscription("a" * 64, "device") == "unavailable"


@pytest.mark.asyncio
async def test_subscription_admission_does_not_wait_for_capability_probe(
    tmp_path: Path, descriptors
) -> None:
    started = asyncio.Event()
    release = asyncio.Event()

    class SlowProbeAdapter(FakeAdapter):
        async def health(self) -> dict:
            started.set()
            await release.wait()
            return await super().health()

    journal = CommandJournal(tmp_path / "journal.sqlite3")
    websocket = AdmissionWebSocket(
        {
            "type": "hello_ack",
            "message_id": "00000000-0000-4000-8000-000000000099",
            "payload": {},
        }
    )
    service = NodeAgentService(
        NODE_ID,
        journal,
        descriptors,
        lambda descriptor: SlowProbeAdapter([], descriptor.instance_id),
    )
    client = ControlClient(
        "https://core.example",
        service,
        journal,
        ssl_context=None,
        connection_factory=lambda *_args, **_kwargs: FakeConnection(websocket),
    )
    stop = asyncio.Event()
    task = asyncio.create_task(client.run_once(stop))
    try:
        await asyncio.wait_for(started.wait(), timeout=2)
        assert (
            await asyncio.wait_for(
                client.authorize_subscription("a" * 64, "device"), timeout=2
            )
            == "allowed"
        )
        assert not any(
            message["type"] == "capability_report" for message in websocket.sent
        )
    finally:
        stop.set()
        await asyncio.wait_for(task, timeout=2)
        release.set()
        journal.close()


@pytest.mark.asyncio
async def test_access_result_is_processed_while_command_is_running(
    tmp_path, descriptors, command_factory
) -> None:
    started = asyncio.Event()
    release = asyncio.Event()

    class SlowAdapter(FakeAdapter):
        async def execute(self, command_type: str, user_id: str) -> AdapterResult:
            started.set()
            await release.wait()
            return await super().execute(command_type, user_id)

    journal = CommandJournal(tmp_path / "journal.sqlite3")
    websocket = AdmissionWebSocket(
        {
            "type": "hello_ack",
            "message_id": "00000000-0000-4000-8000-000000000099",
            "payload": {},
        }
    )
    service = NodeAgentService(
        NODE_ID,
        journal,
        descriptors,
        lambda descriptor: SlowAdapter([], descriptor.instance_id),
    )
    client = ControlClient(
        "https://core.example",
        service,
        journal,
        ssl_context=None,
        heartbeat_interval_seconds=3600,
        connection_factory=lambda *_args, **_kwargs: FakeConnection(websocket),
    )
    stop = asyncio.Event()
    task = asyncio.create_task(client.run_once(stop))
    try:
        for _ in range(100):
            if client._websocket is not None:
                break
            await asyncio.sleep(0.01)
        assert client._websocket is not None
        await websocket.queue.put(command_factory())
        await asyncio.wait_for(started.wait(), timeout=2)
        assert (
            await asyncio.wait_for(
                client.authorize_subscription("a" * 64, "device"), timeout=2
            )
            == "allowed"
        )
    finally:
        release.set()
        stop.set()
        await task
        journal.close()


@pytest.mark.asyncio
async def test_control_channel_sends_durable_ack_before_effect(
    tmp_path: Path, descriptors, command_factory
) -> None:
    journal = CommandJournal(tmp_path / "journal.sqlite3")
    events: list[str] = []

    def factory(descriptor):
        return FakeAdapter(events, descriptor.instance_id)

    service = NodeAgentService(NODE_ID, journal, descriptors, factory)
    command = command_factory()
    hello_ack = {
        "schema_version": "1.0",
        "api_version": "1.0",
        "type": "hello_ack",
        "message_id": "00000000-0000-4000-8000-000000000099",
        "node_id": NODE_ID,
        "timestamp": command["timestamp"],
        "payload": {
            "connection_id": "test",
            "selected_api_version": "1.0",
            "heartbeat_interval_seconds": 20,
            "offline_after_seconds": 90,
            "core_desired_revision": 1,
            "sync_action": "in_sync",
        },
    }
    websocket = FakeWebSocket(hello_ack, [command], events)
    connection_options: dict = {}

    def connection_factory(*_args, **kwargs):
        connection_options.update(kwargs)
        return FakeConnection(websocket)

    client = ControlClient(
        "https://core.example",
        service,
        journal,
        ssl_context=None,
        heartbeat_interval_seconds=3600,
        connection_factory=connection_factory,
    )
    await client.run_once(__import__("asyncio").Event())

    types = [message["type"] for message in websocket.sent]
    assert types[:4] == [
        "hello",
        "capability_report",
        "version_report",
        "traffic_report",
    ]
    assert "command_ack" in types
    assert "command_result" in types
    assert events.index("send:command_ack") < events.index(
        f"effect:{descriptors[0].instance_id}"
    )
    assert journal.get(command["payload"]["command_id"]).status == "succeeded"
    assert journal.get_metadata("last_core_message_id", "") == command["message_id"]
    assert connection_options["ping_timeout"] == 60
    assert connection_options["ping_interval"] == 30
    assert journal.pending_outbound() == []
    journal.close()


@pytest.mark.asyncio
async def test_result_survives_disconnect_until_core_ack(
    tmp_path: Path, descriptors, command_factory
) -> None:
    journal = CommandJournal(tmp_path / "journal.sqlite3")
    events: list[str] = []
    service = NodeAgentService(
        NODE_ID,
        journal,
        descriptors,
        lambda descriptor: FakeAdapter(events, descriptor.instance_id),
    )
    command = command_factory()
    hello_ack = {
        "type": "hello_ack",
        "message_id": "00000000-0000-4000-8000-000000000099",
        "payload": {"enabled_features": ["result_ack.v1"]},
    }
    first = FakeWebSocket(hello_ack, [command], events)
    client = ControlClient(
        "https://core.example",
        service,
        journal,
        ssl_context=None,
        heartbeat_interval_seconds=3600,
        connection_factory=lambda *_args, **_kwargs: FakeConnection(first),
    )
    await client.run_once(asyncio.Event())
    result = next(message for message in first.sent if message["type"] == "command_result")
    assert journal.pending_outbound() == [result]

    ack = {
        "type": "result_ack",
        "message_id": "00000000-0000-4000-8000-000000000098",
        "payload": {
            "result_message_id": result["message_id"],
            "command_id": command["payload"]["command_id"],
        },
    }
    second = FakeWebSocket(hello_ack, [ack], events)
    client.connection_factory = lambda *_args, **_kwargs: FakeConnection(second)
    await client.run_once(asyncio.Event())
    assert result in second.sent
    assert journal.pending_outbound() == []
    assert events.count(f"effect:{descriptors[0].instance_id}") == 1
    journal.close()


def test_stream_url_is_outbound_wss_only() -> None:
    assert (
        _stream_url("https://core.example/api")
        == "wss://core.example/control/v1/stream"
    )
    with pytest.raises(ValueError):
        _stream_url("http://core.example")


def test_ssl_context_keeps_system_roots_and_adds_private_ca(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    context = Mock()
    monkeypatch.setattr(
        "node_agent.control.ssl.create_default_context", Mock(return_value=context)
    )
    certificate = tmp_path / "node.crt"
    private_key = tmp_path / "node.key"
    private_ca = tmp_path / "private-ca.crt"

    assert build_ssl_context(certificate, private_key, private_ca) is context
    context.load_verify_locations.assert_called_once_with(cafile=str(private_ca))
    context.load_cert_chain.assert_called_once_with(
        certfile=str(certificate), keyfile=str(private_key)
    )


@pytest.mark.asyncio
async def test_control_channel_stops_while_waiting_for_message(
    tmp_path: Path, descriptors, command_factory
) -> None:
    journal = CommandJournal(tmp_path / "journal.sqlite3")
    command = command_factory()
    hello_ack = {
        "type": "hello_ack",
        "message_id": "00000000-0000-4000-8000-000000000099",
        "node_id": NODE_ID,
        "timestamp": command["timestamp"],
        "payload": {},
    }
    websocket = BlockingWebSocket(hello_ack, [], [])
    client = ControlClient(
        "https://core.example",
        NodeAgentService(NODE_ID, journal, descriptors),
        journal,
        ssl_context=None,
        heartbeat_interval_seconds=3600,
        connection_factory=lambda *_args, **_kwargs: FakeConnection(websocket),
    )
    stop = asyncio.Event()
    task = asyncio.create_task(client.run_once(stop))
    await asyncio.sleep(0)
    stop.set()
    await asyncio.wait_for(task, timeout=1)
    journal.close()

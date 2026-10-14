from __future__ import annotations

import hashlib
import http.client
import json
import socket
import sqlite3
import threading
from http.server import ThreadingHTTPServer

import pytest

from node_agent.journal import CommandJournal, JournalError, _subscription_digest
from node_agent.service import NodeAgentService
from node_agent.subscription_edge import make_handler, request_admission


def _payload(
    command_id: int, token_hash: str, content: str, headers: dict[str, str]
) -> dict:
    return {
        "command_id": command_id,
        "command_type": "subscription.upsert",
        "token_hash": token_hash,
        "content": content,
        "headers": headers,
        "digest": _subscription_digest(content, headers),
    }


def test_legacy_cache_migrates_to_hash_and_edge_serves_exact_snapshot(tmp_path) -> None:
    path = tmp_path / "journal.sqlite3"
    with sqlite3.connect(path) as db:
        db.execute(
            "CREATE TABLE subscription_cache (token TEXT PRIMARY KEY, content TEXT, headers_json TEXT)"
        )
        db.execute(
            "INSERT INTO subscription_cache VALUES (?, ?, ?)",
            (
                "legacy-secret",
                "vless://example\n",
                json.dumps(
                    {
                        "profile-title": "VPN",
                        "content-type": "text/plain; charset=utf-8",
                    }
                ),
            ),
        )
    journal = CommandJournal(path)
    assert journal.subscription_get("legacy-secret") == (
        "vless://example\n",
        {"profile-title": "VPN", "content-type": "text/plain; charset=utf-8"},
    )
    assert "legacy-secret" not in str(journal.subscription_manifest())
    server = ThreadingHTTPServer(
        ("127.0.0.1", 0), make_handler(journal, lambda _token, _hwid: "allowed")
    )
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        conn = http.client.HTTPConnection("127.0.0.1", server.server_port)
        conn.request(
            "GET", "/subscription/legacy-secret", headers={"X-HWID": "test-device"}
        )
        response = conn.getresponse()
        assert response.status == 200
        assert response.getheader("Cache-Control") == "no-store"
        assert response.read() == b"vless://example\n"
        assert response.getheader("profile-title") == "VPN"
        conn.close()
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)
        journal.close()


def test_read_only_edge_journal_does_not_attempt_migration(tmp_path) -> None:
    path = tmp_path / "journal.sqlite3"
    writer = CommandJournal(path)
    try:
        reader = CommandJournal(path, read_only=True)
        try:
            assert reader.subscription_manifest() == {}
            with pytest.raises(sqlite3.OperationalError):
                reader._connection.execute("CREATE TABLE should_not_exist (id INTEGER)")
        finally:
            reader.close()
    finally:
        writer.close()


def test_edge_fails_closed_without_hwid_or_core(tmp_path) -> None:
    journal = CommandJournal(tmp_path / "journal.sqlite3")
    token = "secret"
    journal.apply_subscription(
        _payload(1, hashlib.sha256(token.encode()).hexdigest(), "vless://test\n", {})
    )
    server = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(journal))
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        conn = http.client.HTTPConnection("127.0.0.1", server.server_port)
        conn.request("GET", f"/subscription/{token}")
        response = conn.getresponse()
        assert response.status == 428
        assert response.getheader("Cache-Control") == "no-store"
        assert b"vless://" not in response.read()
        conn.request("GET", f"/subscription/{token}", headers={"X-HWID": "device"})
        response = conn.getresponse()
        assert response.status == 503
        assert response.getheader("Cache-Control") == "no-store"
        assert b"vless://" not in response.read()
        conn.close()
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)
        journal.close()


@pytest.mark.parametrize(
    ("decision", "expected_status"),
    [("blocked", 423), ("device_limit_reached", 403)],
)
def test_blocked_admission_denies_even_stale_replica(
    tmp_path, decision: str, expected_status: int
) -> None:
    journal = CommandJournal(tmp_path / "journal.sqlite3")
    token = "secret"
    journal.apply_subscription(
        _payload(1, hashlib.sha256(token.encode()).hexdigest(), "vless://test\n", {})
    )
    server = ThreadingHTTPServer(
        ("127.0.0.1", 0), make_handler(journal, lambda _token, _hwid: decision)
    )
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        conn = http.client.HTTPConnection("127.0.0.1", server.server_port)
        conn.request("GET", f"/subscription/{token}", headers={"X-HWID": "device"})
        response = conn.getresponse()
        assert response.status == expected_status
        assert response.getheader("Cache-Control") == "no-store"
        assert b"vless://" not in response.read()
        conn.close()
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)
        journal.close()


@pytest.mark.asyncio
@pytest.mark.skipif(not hasattr(socket, "AF_UNIX"), reason="requires Unix sockets")
async def test_edge_admission_uses_local_socket_without_plain_token_on_wire(
    tmp_path, monkeypatch
) -> None:
    import asyncio

    from node_agent.control import ControlClient

    journal = CommandJournal(tmp_path / "journal.sqlite3")
    control = ControlClient(
        "https://core.example",
        NodeAgentService("10", journal, []),
        journal,
        ssl_context=None,
    )
    captured = {}

    async def allow(digest: str, hwid: str) -> str:
        captured.update({"digest": digest, "hwid": hwid})
        return "allowed"

    monkeypatch.setattr(control, "authorize_subscription", allow)
    path = tmp_path / "admission.sock"
    server = await asyncio.start_unix_server(control.local_auth_handler, path=str(path))
    try:
        decision = await asyncio.to_thread(request_admission, path, "secret", "device")
        assert decision == "allowed"
        assert captured == {
            "digest": hashlib.sha256(b"secret").hexdigest(),
            "hwid": "device",
        }
    finally:
        server.close()
        await server.wait_closed()
        journal.close()
    assert request_admission(path, "secret", "device") == "unavailable"


@pytest.mark.asyncio
async def test_old_core_payload_is_accepted_during_staged_rollout(
    tmp_path, command_factory
) -> None:
    journal = CommandJournal(tmp_path / "journal.sqlite3")
    service = NodeAgentService("10", journal, [])
    command = command_factory("subscription.upsert", command_id=20)
    command["payload"].pop("base_revision")
    command["payload"].update(
        {
            "token": "old-core-token",
            "content": "vless://old\n",
            "headers": {"profile-title": "Old"},
        }
    )
    accepted = service.accept_command(command)
    result = await service.execute_command(command, accepted.acceptance)
    assert result["payload"]["status"] == "succeeded"
    assert journal.subscription_get("old-core-token") == (
        "vless://old\n",
        {"profile-title": "Old"},
    )
    delete = command_factory("subscription.delete", command_id=21, desired_revision=2)
    delete["payload"].pop("base_revision")
    delete["payload"]["token"] = "old-core-token"
    accepted = service.accept_command(delete)
    result = await service.execute_command(delete, accepted.acceptance)
    assert result["payload"]["status"] == "succeeded"
    assert journal.subscription_gone("old-core-token")
    journal.close()


@pytest.mark.asyncio
async def test_versioned_replica_updates_headers_and_rejects_stale_commands(
    tmp_path, command_factory
) -> None:
    journal = CommandJournal(tmp_path / "journal.sqlite3")
    service = NodeAgentService("10", journal, [])
    import hashlib

    token_digest = hashlib.sha256(b"secret").hexdigest()
    first = command_factory("subscription.upsert", command_id=100, desired_revision=1)
    first["payload"].pop("base_revision")
    first["payload"].update(
        _payload(100, token_digest, "old\n", {"profile-title": "Old"})
    )
    accepted = service.accept_command(first)
    assert accepted.ack["payload"]["status"] == "accepted"
    result = await service.execute_command(first, accepted.acceptance)
    assert result["payload"]["status"] == "succeeded"
    assert journal.subscription_get("secret") == ("old\n", {"profile-title": "Old"})

    second = command_factory("subscription.upsert", command_id=101, desired_revision=2)
    second["payload"].pop("base_revision")
    second["payload"].update(
        _payload(101, token_digest, "old\n", {"profile-title": "New"})
    )
    accepted = service.accept_command(second)
    result = await service.execute_command(second, accepted.acceptance)
    assert result["payload"]["status"] == "succeeded"
    assert journal.subscription_get("secret") == ("old\n", {"profile-title": "New"})
    assert journal.subscription_manifest()[token_digest] == second["payload"]["digest"]

    journal.apply_subscription(_payload(99, token_digest, "stale", {}))
    assert journal.subscription_get("secret")[0] == "old\n"
    journal.set_applied_revision(1)
    assert journal.applied_revision() == 2
    with pytest.raises(JournalError):
        journal.apply_subscription(_payload(102, token_digest, "bad", {"Date": "now"}))

    journal.apply_subscription(
        {
            "command_id": 103,
            "command_type": "subscription.delete",
            "token_hash": token_digest,
            "digest": "deleted",
        }
    )
    assert journal.subscription_get("secret") is None
    assert journal.subscription_gone("secret") is True
    journal.apply_subscription(_payload(102, token_digest, "resurrect", {}))
    assert journal.subscription_get("secret") is None
    journal.close()

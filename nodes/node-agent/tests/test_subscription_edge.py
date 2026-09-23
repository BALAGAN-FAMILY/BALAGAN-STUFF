from __future__ import annotations

from pathlib import Path

from node_agent.journal import CommandJournal
from node_agent.subscription_edge import SubscriptionEdgeServer


def test_subscription_cache_round_trip(tmp_path: Path) -> None:
    database = tmp_path / "journal.sqlite3"
    journal = CommandJournal(database)
    journal.upsert_subscription(
        "token-1",
        "vless://example\n",
        {"X-Balagan-Subscription-Status": "active"},
        3,
    )
    cached = journal.subscription("token-1")
    assert cached is not None
    assert cached["content"] == "vless://example\n"
    assert cached["generation"] == 3
    server = SubscriptionEdgeServer(("127.0.0.1", 0), database)
    try:
        assert server.lookup("token-1")["content"] == "vless://example\n"
    finally:
        server.server_close()
        journal.close()


def test_subscription_delete_is_idempotent(tmp_path: Path) -> None:
    journal = CommandJournal(tmp_path / "journal.sqlite3")
    journal.delete_subscription("missing")
    journal.upsert_subscription("token", "content", {}, 1)
    journal.delete_subscription("token")
    assert journal.subscription("token") is None
    journal.close()

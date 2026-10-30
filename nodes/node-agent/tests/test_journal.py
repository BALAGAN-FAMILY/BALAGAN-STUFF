from __future__ import annotations

import copy
import sqlite3
import uuid
from datetime import timedelta
from pathlib import Path

import pytest

from node_agent.journal import CommandJournal, ReplayConflict, StaleGeneration


def _result(command: dict, status: str = "succeeded") -> dict:
    return {
        "schema_version": "1.0",
        "api_version": "1.0",
        "type": "command_result",
        "message_id": str(uuid.uuid4()),
        "node_id": command["node_id"],
        "timestamp": command["timestamp"],
        "payload": {
            "command_id": command["payload"]["command_id"],
            "status": status,
            "desired_revision": command["payload"]["desired_revision"],
            "started_at": command["timestamp"],
            "finished_at": command["timestamp"],
            "effects": [],
        },
    }


def test_command_replay_is_durable_and_effect_is_seen_once(
    tmp_path: Path, command_factory
) -> None:
    path = tmp_path / "journal.sqlite3"
    command = command_factory()
    journal = CommandJournal(path)
    first = journal.accept(command)
    assert first.duplicate is False
    client_uuid = journal.client_uuid(str(command["payload"]["user"]["user_id"]))
    assert str(uuid.UUID(client_uuid)) == client_uuid
    journal.mark_running(first.command_id)
    journal.mark_result(first.command_id, _result(command))
    journal.close()

    reopened = CommandJournal(path)
    for delivery in range(100):
        replay = copy.deepcopy(command)
        replay["message_id"] = str(uuid.uuid4())
        acceptance = reopened.accept(replay)
        assert acceptance.duplicate is True
        assert acceptance.status == "succeeded"
        assert acceptance.result is not None
        assert reopened.client_uuid(
            str(command["payload"]["user"]["user_id"])
        ) == client_uuid
    reopened.close()


def test_existing_journal_gets_a_durable_client_uuid(tmp_path: Path) -> None:
    path = tmp_path / "journal.sqlite3"
    connection = sqlite3.connect(path)
    connection.execute(
        """
        CREATE TABLE user_generations (
            user_id TEXT PRIMARY KEY,
            highest_generation INTEGER NOT NULL,
            deleted INTEGER NOT NULL DEFAULT 0
        )
        """
    )
    connection.execute(
        "INSERT INTO user_generations(user_id, highest_generation) VALUES ('1', 1)"
    )
    connection.commit()
    connection.close()

    journal = CommandJournal(path)
    client_uuid = journal.client_uuid("1")
    assert str(uuid.UUID(client_uuid)) == client_uuid
    journal.close()

    reopened = CommandJournal(path)
    assert reopened.client_uuid("1") == client_uuid
    reopened.close()


def test_same_command_id_with_different_payload_is_rejected(
    tmp_path: Path, command_factory
) -> None:
    journal = CommandJournal(tmp_path / "journal.sqlite3")
    command = command_factory()
    journal.accept(command)
    changed = copy.deepcopy(command)
    changed["payload"]["user"]["enabled"] = False
    with pytest.raises(ReplayConflict):
        journal.accept(changed)
    journal.close()


def test_generation_fencing_survives_delete_and_restart(
    tmp_path: Path, command_factory
) -> None:
    path = tmp_path / "journal.sqlite3"
    journal = CommandJournal(path)
    delete = command_factory("user.delete", generation=1)
    accepted = journal.accept(delete)
    journal.mark_running(accepted.command_id)
    journal.mark_result(accepted.command_id, _result(delete))
    journal.close()

    reopened = CommandJournal(path)
    deleted_generation_uuid = reopened.client_uuid(
        str(delete["payload"]["user_id"])
    )
    with pytest.raises(StaleGeneration):
        reopened.accept(
            command_factory(
                "user.enable", generation=1, base_revision=1, desired_revision=2
            )
        )
    newer = reopened.accept(
        command_factory(
            "user.upsert", generation=2, base_revision=1, desired_revision=2
        )
    )
    assert newer.duplicate is False
    assert reopened.client_uuid(
        str(delete["payload"]["user_id"])
    ) != deleted_generation_uuid
    stale_delete = command_factory(
        "user.delete", generation=1, base_revision=2, desired_revision=3
    )
    with pytest.raises(StaleGeneration):
        reopened.accept(stale_delete)
    reopened.close()


def test_targeted_delete_does_not_tombstone_generation(
    tmp_path: Path, command_factory
) -> None:
    path = tmp_path / "journal.sqlite3"
    journal = CommandJournal(path)
    delete = command_factory(
        "user.delete", generation=1, targets=["test-xhttp-cdn"]
    )
    delete["payload"]["tombstone_generation"] = False
    accepted = journal.accept(delete)
    journal.mark_result(accepted.command_id, _result(delete))
    journal.close()

    reopened = CommandJournal(path)
    upsert = reopened.accept(
        command_factory(
            "user.upsert",
            generation=1,
            base_revision=1,
            desired_revision=2,
            targets=["test-xhttp-direct"],
        )
    )
    assert upsert.duplicate is False
    reopened.close()


def test_outbound_result_spool_is_durable(tmp_path: Path) -> None:
    path = tmp_path / "journal.sqlite3"
    journal = CommandJournal(path)
    message = {"message_id": str(uuid.uuid4()), "type": "command_result"}
    journal.enqueue_outbound(message["message_id"], message)
    journal.close()

    reopened = CommandJournal(path)
    assert reopened.pending_outbound() == [message]
    reopened.mark_outbound_sent(message["message_id"])
    assert reopened.pending_outbound() == []
    reopened.close()


def test_result_ack_must_match_command(tmp_path: Path) -> None:
    journal = CommandJournal(tmp_path / "journal.sqlite3")
    message_id = str(uuid.uuid4())
    message = {
        "message_id": message_id,
        "type": "command_result",
        "payload": {"command_id": 7},
    }
    journal.enqueue_outbound(message_id, message)
    assert not journal.acknowledge_outbound_result(message_id, 8)
    assert journal.pending_outbound() == [message]
    assert journal.acknowledge_outbound_result(message_id, 7)
    assert journal.pending_outbound() == []
    journal.close()


def test_result_ack_discards_confirmed_subscription_command(tmp_path: Path, command_factory) -> None:
    journal = CommandJournal(tmp_path / "journal.sqlite3")
    command = command_factory("subscription.upsert")
    accepted = journal.accept(command)
    journal.mark_result(accepted.command_id, _result(command))
    message_id = str(uuid.uuid4())
    journal.enqueue_outbound(
        message_id,
        {
            "message_id": message_id,
            "type": "command_result",
            "payload": {"command_id": command["payload"]["command_id"]},
        },
    )

    assert journal.acknowledge_outbound_result(
        message_id, command["payload"]["command_id"]
    )
    assert journal.get(accepted.command_id) is None
    assert journal.pending_outbound() == []
    journal.close()


def test_compaction_keeps_unacknowledged_subscription_result(
    tmp_path: Path, command_factory
) -> None:
    journal = CommandJournal(tmp_path / "journal.sqlite3")
    sent_command = command_factory("subscription.upsert")
    pending_command = command_factory("subscription.upsert")
    for command in (sent_command, pending_command):
        accepted = journal.accept(command)
        journal.mark_result(accepted.command_id, _result(command))
        journal._connection.execute(
            "UPDATE commands SET updated_at = '2020-01-01T00:00:00Z' "
            "WHERE command_id = ?",
            (accepted.command_id,),
        )

    sent_message_id = str(uuid.uuid4())
    pending_message_id = str(uuid.uuid4())
    journal.enqueue_outbound(
        sent_message_id,
        {
            "message_id": sent_message_id,
            "type": "command_result",
            "payload": {"command_id": sent_command["payload"]["command_id"]},
        },
    )
    journal.mark_outbound_sent(sent_message_id)
    journal._connection.execute(
        "UPDATE outbound_messages SET sent_at = '2020-01-01T00:00:00Z' "
        "WHERE message_id = ?",
        (sent_message_id,),
    )
    journal.enqueue_outbound(
        pending_message_id,
        {
            "message_id": pending_message_id,
            "type": "command_result",
            "payload": {"command_id": pending_command["payload"]["command_id"]},
        },
    )

    retired = journal.compact_retired_subscription_history(
        retention=timedelta(hours=1)
    )

    assert retired == {"outbound_messages": 1, "subscription_commands": 1}
    assert journal.get(str(sent_command["payload"]["command_id"])) is None
    assert journal.get(str(pending_command["payload"]["command_id"])) is not None
    assert journal.pending_outbound() == [
        {
            "message_id": pending_message_id,
            "type": "command_result",
            "payload": {"command_id": pending_command["payload"]["command_id"]},
        }
    ]
    journal.close()


def test_unacknowledged_results_retry_in_bounded_fair_batches(tmp_path: Path) -> None:
    path = tmp_path / "journal.sqlite3"
    journal = CommandJournal(path)
    messages = [
        {"message_id": str(uuid.uuid4()), "type": "command_result"}
        for _ in range(3)
    ]
    for message in messages:
        journal.enqueue_outbound(message["message_id"], message)
    first = journal.pending_outbound(limit=2, retry_after_seconds=120)
    assert len(first) == 2
    for message in first:
        journal.mark_outbound_attempted(message["message_id"])
    assert journal.pending_outbound(limit=2, retry_after_seconds=120) == [messages[2]]
    journal.close()

    reopened = CommandJournal(path)
    assert reopened.pending_outbound(limit=2, retry_after_seconds=120) == [
        messages[2]
    ]
    assert reopened.pending_outbound(limit=2, retry_after_seconds=0)[0] == messages[2]
    reopened.close()

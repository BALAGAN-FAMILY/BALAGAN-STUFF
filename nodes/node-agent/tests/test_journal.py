from __future__ import annotations

import copy
import uuid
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
    stale_delete = command_factory(
        "user.delete", generation=1, base_revision=2, desired_revision=3
    )
    with pytest.raises(StaleGeneration):
        reopened.accept(stale_delete)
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

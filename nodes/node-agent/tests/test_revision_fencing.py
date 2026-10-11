from __future__ import annotations

import asyncio
import json

import pytest
from jsonschema import Draft202012Validator, FormatChecker
from test_service import REPO, _service

from node_agent.journal import CommandJournal


def command(factory, kind, revision, *, user_id=1, targets=None):
    msg = factory(kind, desired_revision=revision, targets=targets)
    msg["payload"].pop("base_revision", None)
    user = msg["payload"]["user"] if kind == "user.upsert" else msg["payload"]
    user["user_id"] = user_id
    return msg


async def execute(service, msg):
    accepted = service.accept_command(msg)
    assert not accepted.rejected
    return await service.execute_command(msg, accepted.acceptance)


@pytest.mark.asyncio
@pytest.mark.parametrize("obsolete", ["user.upsert", "user.enable", "user.delete"])
async def test_older_command_cannot_undo_newer_disable(
    tmp_path, descriptors, command_factory, obsolete
):
    service, journal, adapters = _service(tmp_path, descriptors)
    await execute(service, command(command_factory, "user.disable", 2))
    old = command(command_factory, obsolete, 1)
    if obsolete == "user.delete":
        old["payload"]["tombstone_generation"] = True
    result = await execute(service, old)
    assert result["payload"]["status"] == "succeeded"
    assert result["payload"]["applied_revision"] is None
    assert all(effect["superseded"] for effect in result["payload"]["effects"])
    assert result["payload"]["client_configs"] == []
    validator = Draft202012Validator(
        json.loads(
            (REPO / "contracts/control/v1/control-message.schema.json").read_text(
                encoding="utf-8"
            )
        ),
        format_checker=FormatChecker(),
    )
    validator.validate(result)
    assert all(
        [kind for kind, _ in a.calls] == ["user.disable"] for a in adapters.values()
    )
    assert journal.applied_revision() == 2
    assert await execute(service, old) == result
    # A superseded delete must not tombstone this generation.
    assert not service.accept_command(
        command(command_factory, "user.enable", 3)
    ).rejected
    journal.close()


@pytest.mark.asyncio
async def test_fences_are_per_user_and_inbound(tmp_path, descriptors, command_factory):
    service, journal, adapters = _service(tmp_path, descriptors)
    first, second = [d.instance_id for d in descriptors[:2]]
    await execute(
        service, command(command_factory, "user.disable", 20, targets=[first])
    )
    result = await execute(service, command(command_factory, "user.upsert", 10))
    assert next(
        e for e in result["payload"]["effects"] if e["inbound_instance_id"] == first
    )["superseded"]
    assert len(adapters[first].calls) == 1
    assert adapters[second].calls[0][0] == "user.upsert"
    await execute(service, command(command_factory, "user.upsert", 1, user_id=2))
    assert len(adapters[first].calls) == 2
    assert journal.applied_revision() == 20
    journal.close()


@pytest.mark.asyncio
async def test_partial_retry_cannot_reenable_a_newly_disabled_target(
    tmp_path, descriptors, command_factory
):
    failing = descriptors[1].instance_id
    service, journal, adapters = _service(tmp_path, descriptors, {failing: "retryable"})
    old = command(command_factory, "user.upsert", 1)
    assert (await execute(service, old))["payload"]["status"] == "retrying"
    adapters[failing].behavior = "success"
    await execute(
        service, command(command_factory, "user.disable", 2, targets=[failing])
    )
    calls_before = len(adapters[failing].calls)
    result = await execute(service, old)
    effects = {e["inbound_instance_id"]: e for e in result["payload"]["effects"]}
    assert effects[failing]["superseded"]
    assert len(adapters[failing].calls) == calls_before
    assert len(result["payload"]["client_configs"]) == 2
    journal.close()


@pytest.mark.asyncio
async def test_accepted_old_command_rechecked_before_execution(
    tmp_path, descriptors, command_factory
):
    service, journal, adapters = _service(tmp_path, descriptors)
    old = command(command_factory, "user.upsert", 1)
    accepted = service.accept_command(old)
    await execute(service, command(command_factory, "user.disable", 2))
    await service.execute_command(old, accepted.acceptance)
    assert all(len(adapter.calls) == 1 for adapter in adapters.values())
    journal.close()


@pytest.mark.asyncio
async def test_upgrade_bootstraps_fences_and_restart_preserves_them(
    tmp_path, descriptors, command_factory
):
    # Mimic a pre-upgrade journal with commands but no fences/initialization marker.
    journal = CommandJournal(tmp_path / "journal.sqlite3")
    latest = command(command_factory, "user.disable", 9)
    journal.accept(latest)
    journal.close()
    service, journal, adapters = _service(tmp_path, descriptors)
    await execute(service, command(command_factory, "user.upsert", 1))
    assert all(not a.calls for a in adapters.values())
    journal.close()
    service, journal, adapters = _service(tmp_path, descriptors)
    await execute(service, command(command_factory, "user.enable", 2))
    assert all(not a.calls for a in adapters.values())
    journal.close()
    # An older rollback image can append commands without touching the fence.
    journal = CommandJournal(tmp_path / "journal.sqlite3")
    journal.accept(command(command_factory, "user.disable", 11))
    journal.close()
    service, journal, adapters = _service(tmp_path, descriptors)
    await execute(service, command(command_factory, "user.upsert", 10))
    assert all(not a.calls for a in adapters.values())
    journal.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("legacy_id", ["1", "legacy-user-uuid"])
async def test_upgrade_reads_legacy_wire_ids_from_normalized_ledger(
    tmp_path, descriptors, command_factory, legacy_id
):
    journal = CommandJournal(tmp_path / "journal.sqlite3")
    latest = command(command_factory, "user.upsert", 9)
    accepted = journal.accept(latest)
    payload = dict(latest["payload"])
    payload["user"] = dict(payload["user"], user_id=legacy_id)
    with journal._transaction():
        journal._connection.execute(
            "UPDATE commands SET user_id=?,payload_json=? WHERE command_id=?",
            (legacy_id, json.dumps(payload), accepted.command_id),
        )
    journal.close()
    service, journal, _ = _service(tmp_path, descriptors)
    fence = journal._connection.execute(
        "SELECT revision FROM target_revision_fences WHERE user_id=?",
        (legacy_id,),
    ).fetchone()
    assert fence["revision"] == 9
    # Validation of newly delivered messages remains strict.
    assert service.accept_command(dict(latest, payload=payload)).rejected
    journal.close()


@pytest.mark.asyncio
async def test_concurrent_execution_finishes_in_order(
    tmp_path, descriptors, command_factory
):
    service, journal, adapters = _service(tmp_path, descriptors)
    old = command(command_factory, "user.upsert", 1)
    accepted_old = service.accept_command(old)
    entered = asyncio.Event()
    release = asyncio.Event()
    first = next(iter(adapters.values()))
    original = first.execute

    async def delayed(kind, user_id):
        if kind == "user.upsert":
            entered.set()
            await release.wait()
        return await original(kind, user_id)

    first.execute = delayed
    task = asyncio.create_task(service.execute_command(old, accepted_old.acceptance))
    await entered.wait()
    new = command(command_factory, "user.disable", 2)
    accepted_new = service.accept_command(new)
    newer_task = asyncio.create_task(
        service.execute_command(new, accepted_new.acceptance)
    )
    release.set()
    await asyncio.gather(task, newer_task)
    assert all(a.calls[-1][0] == "user.disable" for a in adapters.values())
    journal.close()


@pytest.mark.asyncio
async def test_pending_old_generation_cannot_modify_new_credentials(
    tmp_path, descriptors, command_factory
):
    service, journal, adapters = _service(tmp_path, descriptors)
    old = command(command_factory, "user.disable", 1)
    accepted = service.accept_command(old)
    newer = command(command_factory, "user.upsert", 2)
    newer["payload"]["user"]["user_generation"] = 2
    await execute(service, newer)
    await service.execute_command(old, accepted.acceptance)
    assert all(len(a.calls) == 1 for a in adapters.values())
    journal.close()

from sqlalchemy import select

from control_plane.models import ClientConfig, Command, CommandOutbox, UserAssignment
from control_plane.services import token_hash

from .helpers import seeded_service
from .test_lifecycle import _result


def test_late_result_cannot_undo_disable_or_publish_old_config(session_factory):
    service, node_id, session = seeded_service(session_factory, "test-xhttp")
    user, _ = service.create_user()
    old = session.scalar(select(Command).where(Command.subscription_id == user.id))
    service.suspend_user(user.id)
    newest = session.scalar(select(Command).order_by(Command.id.desc()))
    effect = [{"inbound_instance_id": "test-xhttp", "status": "applied"}]
    service.apply_command_result(node_id, _result(newest, effect, [], "succeeded"))
    config = [
        {
            "inbound_instance_id": "test-xhttp",
            "config_type": "uri",
            "media_type": "text/uri-list",
            "content": "synthetic-stale-config",
            "content_hash": "sha256:synthetic",
        }
    ]
    service.apply_command_result(node_id, _result(old, effect, config, "succeeded"))
    assignment = session.scalar(select(UserAssignment))
    assert assignment.actual_status == assignment.desired_status == "suspended"
    assert not session.scalars(select(ClientConfig)).all()
    assert (
        session.scalar(
            select(CommandOutbox).where(CommandOutbox.command_id == old.id)
        ).status
        == "completed"
    )


def test_fourth_hwid_block_fences_late_upsert_result(session_factory):
    service, node_id, session = seeded_service(session_factory, "test-xhttp")
    service.device_hmac_key = b"synthetic-device-key" * 2
    user, raw_token = service.create_user()
    old = session.scalar(select(Command).where(Command.subscription_id == user.id))
    for device in ("first", "second", "third"):
        assert service.authorize_device(token_hash(raw_token), device) == "allowed"
    assert service.authorize_device(token_hash(raw_token), "fourth") == "blocked"
    disable = session.scalar(select(Command).order_by(Command.id.desc()))
    effect = [{"inbound_instance_id": "test-xhttp", "status": "applied"}]
    service.apply_command_result(node_id, _result(disable, effect, [], "succeeded"))
    service.apply_command_result(
        node_id,
        _result(
            old,
            effect,
            [
                {
                    "inbound_instance_id": "test-xhttp",
                    "config_type": "uri",
                    "media_type": "text/uri-list",
                    "content": "synthetic-stale-config",
                    "content_hash": "sha256:synthetic",
                }
            ],
            "succeeded",
        ),
    )
    assignment = session.scalar(select(UserAssignment))
    assert assignment.actual_status == assignment.desired_status == "suspended"
    assert not session.scalars(select(ClientConfig)).all()


def test_late_retry_is_retired_without_changing_current_assignment(session_factory):
    service, node_id, session = seeded_service(session_factory, "test-xhttp")
    user, _ = service.create_user()
    old = session.scalar(select(Command).where(Command.subscription_id == user.id))
    service.suspend_user(user.id)
    service.apply_command_result(
        node_id,
        _result(
            old,
            [{"inbound_instance_id": "test-xhttp", "status": "retrying"}],
            [],
            "retrying",
        ),
    )
    assert old.status == "succeeded"
    assert (
        session.scalar(
            select(CommandOutbox).where(CommandOutbox.command_id == old.id)
        ).status
        == "completed"
    )
    assert session.scalar(select(UserAssignment)).actual_status == "pending"


def test_only_superseded_inbound_is_ignored(session_factory):
    service, node_id, session = seeded_service(session_factory, "test-a", "test-b")
    user, _ = service.create_user()
    old = session.scalar(select(Command).where(Command.subscription_id == user.id))
    assignments = session.scalars(
        select(UserAssignment).order_by(UserAssignment.id)
    ).all()
    assignments[0].desired_revision = old.desired_revision + 1
    assignments[0].desired_status = "suspended"
    session.commit()
    targets = old.payload["payload"]["target_inbound_instance_ids"]
    service.apply_command_result(
        node_id,
        _result(
            old,
            [{"inbound_instance_id": t, "status": "applied"} for t in targets],
            [],
            "succeeded",
        ),
    )
    assert assignments[0].actual_status == "pending"
    assert assignments[1].actual_status == "active"

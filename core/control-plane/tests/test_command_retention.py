from datetime import timedelta

import pytest
from sqlalchemy import select

from control_plane.command_retention import prune_replica_commands
from control_plane.crypto import ConfigCipher
from control_plane.models import Command, CommandOutbox, utcnow
from control_plane.services import CoreService, NotFound
from control_plane.subscription_replica import latest_replica_command

from .helpers import TEST_FERNET_KEY


def test_replica_history_keeps_recent_results_and_live_commands(session_factory):
    with session_factory() as session:
        core = CoreService(
            session,
            public_url="https://core.example",
            config_cipher=ConfigCipher(TEST_FERNET_KEY),
        )
        node = core.register_node("edge", pool="subscription-edge")
        user, _ = core.create_user()
        other, _ = core.create_user()
        now = utcnow()
        old = now - timedelta(days=10)

        def add(
            kind, *, status="succeeded", updated_at=old, outbox="completed", subscription=user
        ):
            command = Command(
                node_id=node.id,
                subscription_id=subscription.id,
                command_type=kind,
                desired_revision=1,
                payload={},
                deadline=old,
                status=status,
                created_at=old,
                updated_at=updated_at,
            )
            session.add(command)
            session.flush()
            session.add(CommandOutbox(command_id=command.id, status=outbox))
            return command.id

        first = add("subscription.upsert")
        old_failure = add("subscription.upsert", status="failed")
        pending = add("subscription.upsert", status="delivered", outbox="delivered")
        unfinished_outbox = add("subscription.upsert", outbox="pending")
        recent = add("subscription.upsert", updated_at=now)
        retained = [add("subscription.upsert") for _ in range(20)]
        # A delete is a different replica kind, and another subscription is a different key.
        latest_delete = add("subscription.delete")
        other_subscription = add("subscription.upsert", subscription=other)
        user_command = add("user.upsert")
        session.commit()
        cutoff = now - timedelta(days=7)
        assert prune_replica_commands(session, cutoff=cutoff, limit=1) == 1
        assert prune_replica_commands(session, cutoff=cutoff, limit=100) == 1
        assert prune_replica_commands(session, cutoff=cutoff, limit=100) == 0
        assert session.get(Command, first) is None
        assert session.get(Command, old_failure) is None
        assert set(session.scalars(select(CommandOutbox.command_id))) >= set(retained)
        assert not set(session.scalars(select(CommandOutbox.command_id))) & {
            first, old_failure
        }
        for identifier in [
            *retained,
            pending,
            unfinished_outbox,
            recent,
            latest_delete,
            other_subscription,
            user_command,
        ]:
            assert session.get(Command, identifier) is not None
        assert latest_replica_command(
            session, node_id=node.id, subscription_id=user.id
        ).id == latest_delete


def test_late_replica_receipt_does_not_change_state(session_factory):
    with session_factory() as session:
        core = CoreService(
            session,
            public_url="https://core.example",
            config_cipher=ConfigCipher(TEST_FERNET_KEY),
        )
        node = core.register_node("edge", pool="subscription-edge")
        vpn = core.register_node("vpn")
        node.applied_revision = 50
        session.commit()
        result = {
            "command_id": 10,
            "status": "succeeded",
            "desired_revision": 12,
            "applied_revision": 12,
            "effects": [],
            "client_configs": [],
        }
        assert core.apply_command_result(node.id, result) is None
        assert node.applied_revision == 50
        with pytest.raises(NotFound):
            core.apply_command_result(node.id, {**result, "desired_revision": 51})
        with pytest.raises(NotFound):
            core.apply_command_result(vpn.id, result)

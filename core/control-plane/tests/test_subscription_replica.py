from __future__ import annotations

import hashlib
from datetime import UTC, datetime, timedelta

from fastapi.testclient import TestClient
from sqlalchemy import select

from control_plane.app import create_app
from control_plane.crypto import ConfigCipher
from control_plane.models import (
    Command,
    InboundInstance,
    SubscriptionToken,
    TrafficCounter,
    utcnow,
)
from control_plane.services import CoreService, token_hash
from control_plane.subscription_replica import (
    latest_replica_command,
    reconcile_subscriptions,
)

from .helpers import TEST_FERNET_KEY, capability_payload, validate_control_message


def test_latest_replica_command_compares_latest_command_per_type(
    session_factory, settings
) -> None:
    settings = settings.model_copy(update={"subscription_replica_node_name": "msk1"})
    with session_factory() as session:
        core = CoreService(
            session,
            public_url=settings.public_url,
            config_cipher=ConfigCipher(TEST_FERNET_KEY),
        )
        node = core.register_node("msk1")
        user, _ = core.create_user()
        assert reconcile_subscriptions(session, core, settings) == 1
        upsert = session.scalar(select(Command).where(Command.node_id == node.id))
        assert upsert is not None
        delete = Command(
            node_id=node.id,
            subscription_id=user.id,
            subscription_generation=user.generation,
            command_type="subscription.delete",
            desired_revision=node.desired_revision + 1,
            payload={},
            deadline=utcnow() + timedelta(minutes=1),
        )
        session.add(delete)
        session.flush()

        assert (
            latest_replica_command(session, node_id=node.id, subscription_id=user.id)
            == delete
        )


def test_legacy_token_and_header_changes_replicate_without_plaintext(
    session_factory, settings, engine
) -> None:
    settings = settings.model_copy(
        update={
            "subscription_replica_node_name": "msk1",
            "subscription_public_url": "https://msk1.example",
        }
    )
    with session_factory() as session:
        core = CoreService(
            session,
            public_url=settings.public_url,
            config_cipher=ConfigCipher(TEST_FERNET_KEY),
        )
        node = core.register_node("msk1")
        user, raw_token = core.create_user(
            expires_at=datetime.now(UTC) + timedelta(days=30)
        )
        token = session.scalar(
            select(SubscriptionToken).where(
                SubscriptionToken.subscription_id == user.id
            )
        )
        assert token is not None
        assert reconcile_subscriptions(session, core, settings) == 1
        command = session.scalar(
            select(Command)
            .where(Command.node_id == node.id)
            .order_by(Command.id.desc())
        )
        assert command is not None
        payload = command.payload["payload"]
        validate_control_message(command.payload)
        assert payload["token_hash"] == token_hash(raw_token)
        assert raw_token not in str(command.payload)
        assert payload["headers"]["subscription-userinfo"]
        assert reconcile_subscriptions(session, core, settings) == 0

        with TestClient(create_app(settings, engine=engine)) as client:
            response = client.get(f"/subscriptions/{raw_token}")
            alias = client.get(f"/subscription/{raw_token}")
        assert response.status_code == alias.status_code == 200
        assert payload["content"] == response.text == alias.text
        for name, value in payload["headers"].items():
            assert response.headers[name] == value
        settings = settings.model_copy(update={"subscription_announcement": "Changed"})
        assert reconcile_subscriptions(session, core, settings) == 1
        updated = session.scalar(
            select(Command)
            .where(Command.node_id == node.id)
            .order_by(Command.id.desc())
        )
        assert updated is not None
        assert updated.payload["payload"]["digest"] != payload["digest"]
        assert (
            updated.payload["payload"]["headers"]["announce"]
            != payload["headers"]["announce"]
        )
        user.expires_at = user.expires_at + timedelta(days=1)
        session.commit()
        assert reconcile_subscriptions(session, core, settings) == 1
        expiry_update = session.scalar(
            select(Command)
            .where(Command.node_id == node.id)
            .order_by(Command.id.desc())
        )
        assert expiry_update is not None
        assert (
            expiry_update.payload["payload"]["headers"]["subscription-userinfo"]
            != updated.payload["payload"]["headers"]["subscription-userinfo"]
        )


def test_missing_edge_manifest_triggers_repair_after_success(
    session_factory, settings
) -> None:
    settings = settings.model_copy(update={"subscription_replica_node_name": "msk1"})
    with session_factory() as session:
        core = CoreService(
            session,
            public_url=settings.public_url,
            config_cipher=ConfigCipher(TEST_FERNET_KEY),
        )
        node = core.register_node("msk1")
        user, _ = core.create_user()
        assert reconcile_subscriptions(session, core, settings) == 1
        first = session.scalar(select(Command).order_by(Command.id.desc()))
        assert first is not None
        first.status = "succeeded"
        session.commit()
        core.update_node_report(
            str(node.id),
            "heartbeat",
            {"sequence": 1, "subscription_replica_manifest": {}},
        )
        assert reconcile_subscriptions(session, core, settings) == 1
        second = session.scalar(select(Command).order_by(Command.id.desc()))
        assert second is not None and second.id > first.id
        assert second.payload["payload"]["token_hash"] == user.token.token_hash
        assert reconcile_subscriptions(session, core, settings) == 0


def test_traffic_only_changes_are_throttled_but_expiry_is_immediate(
    session_factory, settings
) -> None:
    settings = settings.model_copy(
        update={
            "subscription_replica_node_name": "msk1",
            "subscription_traffic_sync_interval_seconds": 900,
        }
    )
    with session_factory() as session:
        core = CoreService(
            session,
            public_url=settings.public_url,
            config_cipher=ConfigCipher(TEST_FERNET_KEY),
        )
        core.register_node("msk1")
        source = core.register_node("source")
        core.update_capabilities(str(source.id), capability_payload("source-xhttp"))
        user, _ = core.create_user(expires_at=utcnow() + timedelta(days=30))
        assert reconcile_subscriptions(session, core, settings) == 1
        first = session.scalar(
            select(Command)
            .where(Command.command_type == "subscription.upsert")
            .order_by(Command.id.desc())
        )
        assert first is not None
        first.status = "succeeded"
        inbound = session.scalar(
            select(InboundInstance).where(InboundInstance.node_id == source.id)
        )
        assert inbound is not None
        counter = TrafficCounter(
            subscription_id=user.id,
            inbound_instance_id=inbound.id,
            upload_bytes=10,
            download_bytes=20,
        )
        session.add(counter)
        session.commit()
        assert reconcile_subscriptions(session, core, settings) == 0

        first.created_at = utcnow() - timedelta(minutes=16)
        session.commit()
        assert reconcile_subscriptions(session, core, settings) == 1
        second = session.scalar(select(Command).order_by(Command.id.desc()))
        assert second is not None and second.id != first.id
        second.status = "succeeded"
        user.expires_at = user.expires_at + timedelta(days=1)
        session.commit()
        assert reconcile_subscriptions(session, core, settings) == 1


def test_revoked_token_queues_tombstone(session_factory, settings) -> None:
    settings = settings.model_copy(update={"subscription_replica_node_name": "msk1"})
    with session_factory() as session:
        core = CoreService(
            session,
            public_url=settings.public_url,
            config_cipher=ConfigCipher(TEST_FERNET_KEY),
        )
        core.register_node("msk1")
        user, _ = core.create_user()
        assert reconcile_subscriptions(session, core, settings) == 1
        user.status = "deleted"
        session.commit()
        assert reconcile_subscriptions(session, core, settings) == 1
        last = session.scalar(select(Command).order_by(Command.id.desc()))
        assert last is not None
        assert last.command_type == "subscription.delete"
        assert last.payload["payload"]["digest"] == "deleted"


def test_deleted_legacy_entry_in_edge_manifest_is_removed(
    session_factory, settings
) -> None:
    settings = settings.model_copy(update={"subscription_replica_node_name": "msk1"})
    with session_factory() as session:
        core = CoreService(
            session,
            public_url=settings.public_url,
            config_cipher=ConfigCipher(TEST_FERNET_KEY),
        )
        node = core.register_node("msk1")
        user, raw_token = core.create_user()
        user.status = "deleted"
        session.commit()
        core.update_node_report(
            str(node.id),
            "heartbeat",
            {
                "sequence": 1,
                "subscription_replica_manifest": {token_hash(raw_token): "old"},
            },
        )
        assert reconcile_subscriptions(session, core, settings) == 1
        last = session.scalar(select(Command).order_by(Command.id.desc()))
        assert last is not None and last.command_type == "subscription.delete"
        last.status = "succeeded"
        session.commit()
        core.update_node_report(
            str(node.id),
            "heartbeat",
            {"sequence": 2, "subscription_replica_manifest": {}},
        )
        assert reconcile_subscriptions(session, core, settings) == 0


def test_published_uri_and_database_name_edits_change_replica_body(
    session_factory, settings
) -> None:
    settings = settings.model_copy(update={"subscription_replica_node_name": "msk1"})
    with session_factory() as session:
        core = CoreService(
            session,
            public_url=settings.public_url,
            config_cipher=ConfigCipher(TEST_FERNET_KEY),
        )
        core.register_node("msk1")
        source = core.register_node("source")
        core.update_capabilities(str(source.id), capability_payload("source-grpc"))
        user, _ = core.create_user(expires_at=datetime.now(UTC) + timedelta(days=30))
        assert reconcile_subscriptions(session, core, settings) == 1
        initial = session.scalar(
            select(Command)
            .where(Command.command_type == "subscription.upsert")
            .order_by(Command.id.desc())
        )
        assert initial is not None
        assert initial.payload["payload"]["content"] == ""
        source_command = session.scalar(
            select(Command)
            .where(Command.node_id == source.id, Command.command_type == "user.upsert")
            .order_by(Command.id.desc())
        )
        assert source_command is not None
        uri = "vless://uuid@source.example:443?type=grpc#old"
        core.apply_command_result(
            str(source.id),
            {
                "command_id": source_command.id,
                "status": "succeeded",
                "applied_revision": source_command.desired_revision,
                "effects": [
                    {"inbound_instance_id": "source-grpc", "status": "applied"}
                ],
                "client_configs": [
                    {
                        "inbound_instance_id": "source-grpc",
                        "config_type": "uri",
                        "media_type": "text/uri-list",
                        "content": uri,
                        "content_hash": "sha256:"
                        + hashlib.sha256(uri.encode()).hexdigest(),
                    }
                ],
            },
        )
        assert reconcile_subscriptions(session, core, settings) == 1
        updated = session.scalar(
            select(Command)
            .where(Command.command_type == "subscription.upsert")
            .order_by(Command.id.desc())
        )
        assert updated is not None
        assert "source.example" in updated.payload["payload"]["content"]
        inbound = session.scalar(
            select(InboundInstance).where(InboundInstance.instance_id == "source-grpc")
        )
        assert inbound is not None
        inbound.name = "Changed in database"
        session.commit()
        assert reconcile_subscriptions(session, core, settings) == 1
        renamed = session.scalar(
            select(Command)
            .where(Command.command_type == "subscription.upsert")
            .order_by(Command.id.desc())
        )
        assert renamed is not None
        assert "Changed%20in%20database" in renamed.payload["payload"]["content"]
        assert (
            renamed.payload["payload"]["digest"] != updated.payload["payload"]["digest"]
        )
        core.update_traffic_report(
            str(source.id),
            {
                "sequence": 1,
                "counter_epoch": "synthetic-epoch",
                "samples": [
                    {
                        "inbound_instance_id": "source-grpc",
                        "user_id": user.id,
                        "upload_bytes": 100,
                        "download_bytes": 200,
                    }
                ],
            },
        )
        assert reconcile_subscriptions(session, core, settings) == 0
        renamed.status = "succeeded"
        renamed.created_at = utcnow() - timedelta(minutes=16)
        session.commit()
        assert reconcile_subscriptions(session, core, settings) == 1
        traffic_update = session.scalar(
            select(Command)
            .where(Command.command_type == "subscription.upsert")
            .order_by(Command.id.desc())
        )
        assert traffic_update is not None
        assert (
            "upload=100; download=200"
            in traffic_update.payload["payload"]["headers"]["subscription-userinfo"]
        )

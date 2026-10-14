from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from control_plane.app import create_app
from control_plane.models import Command, Subscription, SubscriptionDevice
from control_plane.services import InvalidTransition, token_hash

from .helpers import seeded_service


def test_paid_reissue_keeps_old_token_until_grace_then_revokes(
    session_factory, settings, engine
) -> None:
    service, _node_id, session = seeded_service(session_factory, "test-xhttp")
    service.device_hmac_key = b"test-hwid-key" * 3
    expiry = datetime.now(UTC) + timedelta(days=18)
    old, old_token = service.create_user(
        telegram_id=123456, expires_at=expiry, access_tier="standard", device_limit=5
    )
    for hwid in ("one", "two"):
        assert (
            service.authorize_device(
                token_hash(old_token),
                hwid,
            )
            == "allowed"
        )
    old_id = old.id
    with TestClient(create_app(settings, engine=engine)) as client:
        headers = {"X-Admin-Key": "synthetic-admin-key"}
        first = client.post(
            f"/api/v1/subscriptions/{old_id}/reissue/prepare", headers=headers
        )
        assert first.status_code == 200
        again = client.post(
            f"/api/v1/subscriptions/{old_id}/reissue/prepare", headers=headers
        )
        assert again.status_code == 200
        assert again.json() == first.json()
        new_id = first.json()["replacement_subscription_id"]
        new_token = first.json()["replacement_url"].rsplit("/", 1)[1]
        assert new_id != old_id and new_token != old_token
        assert (
            client.post(
                f"/api/v1/subscriptions/{old_id}/reissue/activate", headers=headers
            ).status_code
            == 409
        )

    with session_factory() as check:
        stored_old = check.get(Subscription, old_id)
        replacement = check.get(Subscription, new_id)
        assert stored_old.status == "active"
        assert stored_old.replacement_retire_at is None
        assert replacement.user_id == stored_old.user_id
        assert replacement.access_tier == stored_old.access_tier
        assert replacement.device_limit == stored_old.device_limit == 5
        assert replacement.expires_at == stored_old.expires_at
        assert (
            check.scalars(
                select(SubscriptionDevice).where(
                    SubscriptionDevice.subscription_id == new_id
                )
            ).all()
            == []
        )

    old = service.activate_paid_reissue(old_id)
    retire_at = old.replacement_retire_at
    assert retire_at is not None
    assert (
        service.authorize_device(
            token_hash(old_token),
            "one",
        )
        == "allowed"
    )
    assert service.retire_replaced_subscriptions(retire_at - timedelta(seconds=1)) == 0
    old.replacement_retire_at = datetime.now(UTC) - timedelta(seconds=1)
    session.commit()
    assert service.authorize_device(token_hash(old_token), "one") == "gone"
    old.replacement_retire_at = retire_at
    session.commit()
    assert service.retire_replaced_subscriptions(retire_at) == 1
    assert service.retire_replaced_subscriptions(retire_at + timedelta(seconds=1)) == 0
    assert (
        service.authorize_device(
            token_hash(old_token),
            "one",
        )
        == "gone"
    )
    assert (
        service.authorize_device(
            token_hash(new_token),
            "new-device",
        )
        == "allowed"
    )
    assert (
        session.scalar(
            select(Command).where(
                Command.subscription_id == old_id,
                Command.command_type == "user.disable",
            )
        )
        is not None
    )
    session.close()


def test_reissue_rejects_family_and_near_expiry(session_factory) -> None:
    service, _node_id, session = seeded_service(session_factory, "test-xhttp")
    family, _ = service.create_user(
        kind="family", family_label="mama", family_owner_telegram_id=123
    )
    near, _ = service.create_user(expires_at=datetime.now(UTC) + timedelta(minutes=4))
    with pytest.raises(InvalidTransition):
        service.prepare_paid_reissue(family.id)
    with pytest.raises(InvalidTransition):
        service.prepare_paid_reissue(near.id)
    session.close()


def test_cancel_pending_reissue_keeps_old_access(session_factory) -> None:
    service, _node_id, session = seeded_service(session_factory, "test-xhttp")
    service.device_hmac_key = b"test-hwid-key" * 3
    old, old_token = service.create_user(
        expires_at=datetime.now(UTC) + timedelta(days=2)
    )
    _, replacement, new_token = service.prepare_paid_reissue(old.id)
    service.cancel_paid_reissue(old.id)
    assert session.get(Subscription, old.id).status == "active"
    assert session.get(Subscription, old.id).replacement_subscription_id is None
    assert service.authorize_device(token_hash(old_token), "device") == "allowed"
    assert service.authorize_device(token_hash(new_token), "device") == "gone"
    assert session.get(Subscription, replacement.id).status in {"deleting", "deleted"}
    _, second, _ = service.prepare_paid_reissue(old.id)
    assert second.id != replacement.id
    session.close()


def test_overage_remains_visible_until_reissue_is_activated(session_factory) -> None:
    service, _node_id, session = seeded_service(session_factory, "test-xhttp")
    service.device_hmac_key = b"test-hwid-key" * 3
    old, raw_token = service.create_user(
        telegram_id=777,
        expires_at=datetime.now(UTC) + timedelta(days=2),
        device_limit=2,
    )
    for hwid in ("a", "b"):
        assert service.authorize_device(token_hash(raw_token), hwid) == "allowed"
    assert (
        service.authorize_device(token_hash(raw_token), "c")
        == "device_limit_reached"
    )
    old.device_limit_exceeded_at = datetime.now(UTC)
    session.add(SubscriptionDevice(subscription_id=old.id, hwid_digest="f" * 64))
    session.commit()
    assert [row["subscription_id"] for row in service.device_overages()] == [old.id]
    service.prepare_paid_reissue(old.id)
    assert [row["subscription_id"] for row in service.device_overages()] == [old.id]
    service.activate_paid_reissue(old.id)
    assert service.device_overages() == []
    session.close()

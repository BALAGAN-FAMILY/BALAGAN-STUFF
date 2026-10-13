from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy import select

from control_plane.app import create_app
from control_plane.crypto import ConfigCipher
from control_plane.models import Command, Subscription
from control_plane.services import CoreService, token_hash
from control_plane.subscription_replica import reconcile_subscriptions

from .helpers import TEST_FERNET_KEY


def test_family_creation_headers_replication_and_revocation(
    settings, engine, session_factory
) -> None:
    settings = settings.model_copy(
        update={
            "family_api_key": SecretStr("synthetic-family-key"),
            "subscription_public_url": "https://msk1.example",
            "subscription_replica_node_name": "msk1",
            "subscription_update_interval_hours": 12,
        }
    )
    with session_factory() as session:
        core = CoreService(
            session,
            public_url=settings.public_url,
            config_cipher=ConfigCipher(TEST_FERNET_KEY),
        )
        core.register_node("msk1")

    with TestClient(create_app(settings, engine=engine)) as client:
        no_key = client.post(
            "/api/v1/family/subscriptions",
            headers={"X-Family-Admin-Id": "123"},
            json={"label": "mama"},
        )
        admin_only = client.post(
            "/api/v1/family/subscriptions",
            headers={"X-Admin-Key": "synthetic-admin-key"},
            json={"label": "mama"},
        )
        assert no_key.status_code == admin_only.status_code == 403
        headers = {"X-Family-Key": "synthetic-family-key", "X-Family-Admin-Id": "123"}
        created = client.post(
            "/api/v1/family/subscriptions", headers=headers, json={"label": "Mama"}
        )
        assert created.status_code == 201
        item = created.json()
        assert item["label"] == "mama"
        assert item["subscription_url"].startswith("https://msk1.example/subscription/")
        raw_token = item["subscription_url"].rsplit("/", 1)[1]
        public = client.get(
            f"/subscriptions/{raw_token}", headers={"X-HWID": "test-device"}
        )
        assert public.status_code == 200
        assert public.headers["profile-title"] == "VPN"
        assert public.headers["profile-update-interval"] == "1"
        for name in (
            "subscription-userinfo",
            "support-url",
            "profile-web-page-url",
            "announce",
        ):
            assert name not in public.headers

        duplicate = client.post(
            "/api/v1/family/subscriptions", headers=headers, json={"label": "MAMA"}
        )
        assert duplicate.status_code == 409
        listed = client.get("/api/v1/family/subscriptions", headers=headers)
        assert listed.status_code == 200
        assert listed.json() == [item]

        with session_factory() as session:
            stored = session.get(Subscription, item["subscription_id"])
            assert stored is not None
            assert stored.kind == "family"
            assert stored.family_owner_telegram_id == 123
            assert stored.expires_at is None
            assert stored.access_tier == "regions"
            core = CoreService(
                session,
                public_url=settings.public_url,
                config_cipher=ConfigCipher(TEST_FERNET_KEY),
            )
            assert reconcile_subscriptions(session, core, settings) == 1
            command = session.scalar(
                select(Command)
                .where(Command.command_type == "subscription.upsert")
                .order_by(Command.id.desc())
            )
            assert command is not None
            replica = command.payload["payload"]
            assert replica["token_hash"] == token_hash(raw_token)
            assert raw_token not in str(command.payload)
            assert replica["content"] == public.text
            assert replica["headers"]["profile-title"] == "VPN"
            assert "subscription-userinfo" not in replica["headers"]

        revoked = client.post(
            f"/api/v1/family/subscriptions/{item['subscription_id']}/revoke",
            headers=headers,
        )
        assert revoked.status_code == 200
        assert revoked.json()["subscription_url"] is None
        assert (
            client.get(
                f"/subscriptions/{raw_token}", headers={"X-HWID": "test-device"}
            ).status_code
            == 410
        )
        with session_factory() as session:
            core = CoreService(
                session,
                public_url=settings.public_url,
                config_cipher=ConfigCipher(TEST_FERNET_KEY),
            )
            assert reconcile_subscriptions(session, core, settings) == 1
            deleted = session.scalar(
                select(Command)
                .where(Command.command_type == "subscription.delete")
                .order_by(Command.id.desc())
            )
            assert deleted is not None
            assert deleted.payload["payload"]["token_hash"] == token_hash(raw_token)


def test_family_scope_cannot_modify_regular_subscription(settings, engine) -> None:
    settings = settings.model_copy(
        update={
            "family_api_key": SecretStr("synthetic-family-key"),
            "subscription_public_url": "https://msk1.example",
        }
    )
    with TestClient(create_app(settings, engine=engine)) as client:
        regular = client.post(
            "/api/v1/users",
            headers={"X-Admin-Key": "synthetic-admin-key"},
            json={},
        )
        assert regular.status_code == 201
        response = client.post(
            f"/api/v1/family/subscriptions/{regular.json()['subscription_id']}/revoke",
            headers={
                "X-Family-Key": "synthetic-family-key",
                "X-Family-Admin-Id": "123",
            },
        )
        assert response.status_code == 404


def test_family_create_requires_edge_url(settings, engine) -> None:
    settings = settings.model_copy(
        update={"family_api_key": SecretStr("synthetic-family-key")}
    )
    with TestClient(create_app(settings, engine=engine)) as client:
        response = client.post(
            "/api/v1/family/subscriptions",
            headers={
                "X-Family-Key": "synthetic-family-key",
                "X-Family-Admin-Id": "123",
            },
            json={"label": "papa"},
        )
    assert response.status_code == 503


def test_each_relative_has_independent_link(settings, engine) -> None:
    settings = settings.model_copy(
        update={
            "family_api_key": SecretStr("synthetic-family-key"),
            "subscription_public_url": "https://msk1.example",
        }
    )
    headers = {"X-Family-Key": "synthetic-family-key", "X-Family-Admin-Id": "123"}
    with TestClient(create_app(settings, engine=engine)) as client:
        mama = client.post(
            "/api/v1/family/subscriptions", headers=headers, json={"label": "mama"}
        ).json()
        papa = client.post(
            "/api/v1/family/subscriptions", headers=headers, json={"label": "papa"}
        ).json()
        assert mama["subscription_id"] != papa["subscription_id"]
        assert mama["subscription_url"] != papa["subscription_url"]
        mama_token = mama["subscription_url"].rsplit("/", 1)[1]
        papa_token = papa["subscription_url"].rsplit("/", 1)[1]
        client.post(
            f"/api/v1/family/subscriptions/{mama['subscription_id']}/revoke",
            headers=headers,
        )
        assert (
            client.get(
                f"/subscription/{mama_token}", headers={"X-HWID": "test-device"}
            ).status_code
            == 410
        )
        assert (
            client.get(
                f"/subscription/{papa_token}", headers={"X-HWID": "test-device"}
            ).status_code
            == 200
        )


def test_family_key_must_differ_from_admin_key(settings, engine) -> None:
    settings = settings.model_copy(
        update={
            "family_api_key": SecretStr("synthetic-admin-key"),
            "subscription_public_url": "https://msk1.example",
        }
    )
    with TestClient(create_app(settings, engine=engine)) as client:
        response = client.get(
            "/api/v1/family/subscriptions",
            headers={"X-Family-Key": "synthetic-admin-key"},
        )
    assert response.status_code == 503


def test_family_owners_are_isolated(settings, engine, session_factory) -> None:
    settings = settings.model_copy(
        update={
            "family_api_key": SecretStr("synthetic-family-key"),
            "subscription_public_url": "https://edge.example",
        }
    )
    first = {"X-Family-Key": "synthetic-family-key", "X-Family-Admin-Id": "5000000001"}
    second = {**first, "X-Family-Admin-Id": "456"}
    path = "/api/v1/family/subscriptions"
    with TestClient(create_app(settings, engine=engine)) as client:
        a_response = client.post(path, headers=first, json={"label": "mama"})
        b_response = client.post(path, headers=second, json={"label": "mama"})
        assert a_response.status_code == b_response.status_code == 201
        a, b = a_response.json(), b_response.json()
        assert client.get(f"{path}/{a['subscription_id']}", headers=first).json() == a
        assert (
            client.get(f"{path}/{a['subscription_id']}", headers=second).status_code
            == 404
        )
        assert a["subscription_url"] != b["subscription_url"]
        assert client.get(path, headers=first).json() == [a]
        assert client.get(path, headers=second).json() == [b]
        assert (
            client.post(path, headers=first, json={"label": "MAMA"}).status_code == 409
        )
        with session_factory() as session:
            assert (
                session.get(Subscription, a["subscription_id"]).family_owner_telegram_id
                == 5000000001
            )

        revoke_a = f"{path}/{a['subscription_id']}/revoke"
        assert client.post(revoke_a, headers=second).status_code == 404
        assert client.get(path, headers=first).json() == [a]
        a_token = a["subscription_url"].rsplit("/", 1)[1]
        b_token = b["subscription_url"].rsplit("/", 1)[1]
        assert (
            client.get(
                f"/subscription/{a_token}", headers={"X-HWID": "test-device"}
            ).status_code
            == 200
        )
        assert client.post(revoke_a, headers=first).status_code == 200
        assert client.post(revoke_a, headers=first).status_code == 200
        # Even a revoked subscription must not be disclosed through another owner.
        assert client.post(revoke_a, headers=second).status_code == 404
        assert (
            client.get(
                f"/subscription/{a_token}", headers={"X-HWID": "test-device"}
            ).status_code
            == 410
        )
        assert (
            client.get(
                f"/subscription/{b_token}", headers={"X-HWID": "test-device"}
            ).status_code
            == 200
        )
        assert client.get(path, headers=second).json() == [b]


@pytest.mark.parametrize("actor", [None, "", "0", "-1", "abc", "1.5", str(2**63)])
def test_family_requires_valid_actor_on_every_operation(
    settings, engine, actor
) -> None:
    settings = settings.model_copy(
        update={
            "family_api_key": SecretStr("synthetic-family-key"),
            "subscription_public_url": "https://edge.example",
        }
    )
    headers = {"X-Family-Key": "synthetic-family-key"}
    if actor is not None:
        headers["X-Family-Admin-Id"] = actor
    path = "/api/v1/family/subscriptions"
    with TestClient(create_app(settings, engine=engine)) as client:
        assert client.get(path, headers=headers).status_code == 422
        assert client.get(f"{path}/1", headers=headers).status_code == 422
        assert (
            client.post(path, headers=headers, json={"label": "mama"}).status_code
            == 422
        )
        assert client.post(f"{path}/1/revoke", headers=headers).status_code == 422


def test_owner_cannot_be_supplied_in_request_body(settings, engine) -> None:
    settings = settings.model_copy(
        update={
            "family_api_key": SecretStr("synthetic-family-key"),
            "subscription_public_url": "https://edge.example",
        }
    )
    with TestClient(create_app(settings, engine=engine)) as client:
        response = client.post(
            "/api/v1/family/subscriptions",
            headers={
                "X-Family-Key": "synthetic-family-key",
                "X-Family-Admin-Id": "123",
            },
            json={"label": "mama", "family_owner_telegram_id": 456},
        )
        assert response.status_code == 422


def test_unowned_family_is_hidden_and_cannot_be_revoked(
    settings, engine, session_factory
) -> None:
    settings = settings.model_copy(
        update={
            "family_api_key": SecretStr("synthetic-family-key"),
            "subscription_public_url": "https://edge.example",
        }
    )
    with session_factory() as session:
        core = CoreService(
            session,
            public_url=settings.public_url,
            config_cipher=ConfigCipher(TEST_FERNET_KEY),
        )
        family, token = core.create_family_subscription("legacy", actor_telegram_id=123)
        family_id = family.id
        family.family_owner_telegram_id = None
        session.commit()
    headers = {"X-Family-Key": "synthetic-family-key", "X-Family-Admin-Id": "123"}
    with TestClient(create_app(settings, engine=engine)) as client:
        assert client.get("/api/v1/family/subscriptions", headers=headers).json() == []
        assert (
            client.post(
                f"/api/v1/family/subscriptions/{family_id}/revoke", headers=headers
            ).status_code
            == 404
        )
        assert (
            client.get(
                f"/subscription/{token}", headers={"X-HWID": "test-device"}
            ).status_code
            == 200
        )

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy import select

from control_plane.app import create_app
from control_plane.crypto import ConfigCipher
from control_plane.messages import envelope
from control_plane.models import Command, Subscription, SubscriptionDevice, utcnow
from control_plane.services import CoreService, token_hash
from control_plane.subscription_replica import reconcile_subscriptions

from .helpers import (
    TEST_FERNET_KEY,
    capability_payload,
    seeded_service,
    validate_control_message,
)


def test_device_admission_messages_match_control_contract() -> None:
    request = envelope(
        node_id=1,
        message_type="subscription.access_request",
        payload={"token_hash": "a" * 64, "hwid": "device-123"},
    )
    validate_control_message(request)
    validate_control_message(
        envelope(
            node_id=1,
            message_type="subscription.access_result",
            correlation_id=request["message_id"],
            payload={"decision": "allowed"},
        )
    )


@pytest.mark.parametrize("limit", [2, 5, 10])
def test_purchased_limit_denies_new_hwid_until_reset(
    limit, session_factory, settings, engine
) -> None:
    service, _, session = seeded_service(session_factory, "test-xhttp")
    user, token = service.create_user(device_limit=limit)
    settings = settings.model_copy(
        update={"subscription_replica_node_name": "test-node"}
    )
    assert reconcile_subscriptions(session, service, settings) == 1
    with TestClient(create_app(settings, engine=engine)) as client:
        path = f"/subscription/{token}"
        for index in range(limit):
            assert (
                client.get(path, headers={"X-HWID": f"device-{index}"}).status_code
                == 200
            )
        usage = client.post(
            "/api/v1/subscriptions/device-usage",
            headers={"X-Admin-Key": "synthetic-admin-key"},
            json={"subscription_ids": [user.id]},
        )
        assert usage.status_code == 200
        assert usage.json()[0]["device_count"] == limit
        assert usage.json()[0]["device_limit"] == limit
        assert client.get(path, headers={"X-HWID": "excess"}).status_code == 403
        assert client.get(path, headers={"X-HWID": "device-0"}).status_code == 200
        usage = client.post(
            "/api/v1/subscriptions/device-usage",
            headers={"X-Admin-Key": "synthetic-admin-key"},
            json={"subscription_ids": [user.id]},
        ).json()[0]
        assert usage["device_count"] == limit
        assert usage["device_limit_exceeded"] is False
        assert usage["device_blocked"] is False
        reset = client.post(
            f"/api/v1/subscriptions/{user.id}/devices/reset",
            headers={"X-Admin-Key": "synthetic-admin-key"},
        )
        assert reset.status_code == 200
        assert reset.json() == {
            "subscription_id": user.id,
            "device_count": 0,
            "device_limit": limit,
        }
        assert client.get(path, headers={"X-HWID": "excess"}).status_code == 200
        usage = client.post(
            "/api/v1/subscriptions/device-usage",
            headers={"X-Admin-Key": "synthetic-admin-key"},
            json={"subscription_ids": [user.id]},
        ).json()[0]
        assert usage["device_count"] == 1
    session.close()


def test_fourth_hwid_is_denied_without_interrupting_existing_devices(
    session_factory, settings, engine
) -> None:
    service, node_id, session = seeded_service(session_factory, "test-xhttp")
    user, token = service.create_user()
    subscription_id = user.id
    settings = settings.model_copy(
        update={"subscription_replica_node_name": "test-node"}
    )
    assert reconcile_subscriptions(session, service, settings) == 1
    with TestClient(create_app(settings, engine=engine)) as client:
        path = f"/subscription/{token}"
        assert client.get(path).status_code == 428
        assert client.get(path, headers={"X-HWID": " "}).status_code == 428
        for hwid in ("device-a", "device-b", "device-c"):
            response = client.get(path, headers={"X-HWID": hwid})
            assert response.status_code == 200
            assert response.headers["subscription-always-hwid-enable"] == "1"
        assert client.get(path, headers={"X-HWID": "DEVICE-A"}).status_code == 200
        assert client.get(path, headers={"X-HWID": "device-d"}).status_code == 403
        assert client.get(path, headers={"X-HWID": "device-a"}).status_code == 200
        admin = client.get(
            f"/api/v1/subscriptions/{subscription_id}",
            headers={"X-Admin-Key": "synthetic-admin-key"},
        )
        assert admin.status_code == 200
        assert admin.json()["device_blocked_at"] is None
        assert admin.json()["device_limit_exceeded_at"] is None
        assert admin.json()["device_count"] == 3
        assert (
            client.get(
                f"/subscriptions/{token}", headers={"X-HWID": "device-a"}
            ).status_code
            == 200
        )
        assert (
            client.post(
                f"/api/v1/subscriptions/{subscription_id}/refresh-configs",
                headers={"X-Admin-Key": "synthetic-admin-key"},
            ).status_code
            == 200
        )
        assert (
            client.post(
                f"/api/v1/subscriptions/{subscription_id}/enable",
                headers={"X-Admin-Key": "synthetic-admin-key"},
            ).status_code
            == 200
        )
        assert (
            client.put(
                f"/api/v1/subscriptions/{subscription_id}/entitlement",
                headers={"X-Admin-Key": "synthetic-admin-key"},
                json={
                    "expires_at": (datetime.now(UTC) + timedelta(days=30)).isoformat()
                },
            ).status_code
            == 200
        )
        assert client.get(path, headers={"X-HWID": "device-a"}).status_code == 200

        violations = client.get(
            "/api/v1/subscriptions/device-overages",
            headers={"X-Admin-Key": "synthetic-admin-key"},
        )
        assert violations.status_code == 200
        assert violations.json() == []

        with session_factory() as check:
            stored = check.get(Subscription, subscription_id)
            assert stored is not None and stored.device_blocked_at is None
            assert stored.device_limit_exceeded_at is None
            devices = list(
                check.scalars(
                    select(SubscriptionDevice).where(
                        SubscriptionDevice.subscription_id == subscription_id
                    )
                )
            )
            assert len(devices) == 3
            assert all(len(item.hwid_digest) == 64 for item in devices)
            assert all("device-" not in item.hwid_digest for item in devices)
            assert check.scalar(
                select(Command).where(
                    Command.subscription_id == subscription_id,
                    Command.command_type == "user.disable",
                )
            ) is None
            replica_service = CoreService(
                check,
                public_url=settings.public_url,
                config_cipher=ConfigCipher(TEST_FERNET_KEY),
            )
            reconcile_subscriptions(check, replica_service, settings)
            assert check.scalar(
                select(Command).where(
                    Command.subscription_id == subscription_id,
                    Command.command_type == "subscription.delete",
                )
            ) is None

        assert (
            client.post(
                f"/api/v1/subscriptions/{subscription_id}/unblock-devices",
                headers={"X-Admin-Key": "wrong"},
                json={},
            ).status_code
            == 403
        )
        unlocked = client.post(
            f"/api/v1/subscriptions/{subscription_id}/unblock-devices",
            headers={"X-Admin-Key": "synthetic-admin-key"},
            json={},
        )
        assert unlocked.status_code == 409
        assert client.get(path, headers={"X-HWID": "device-d"}).status_code == 403
        with session_factory() as check:
            assert check.get(Subscription, subscription_id).device_blocked_at is None
            assert (
                len(
                    list(
                        check.scalars(
                            select(SubscriptionDevice).where(
                                SubscriptionDevice.subscription_id == subscription_id
                            )
                        )
                    )
                )
                == 3
            )
        assert (
            client.post(
                f"/api/v1/subscriptions/{subscription_id}/devices/reset",
                headers={"X-Admin-Key": "wrong"},
            ).status_code
            == 403
        )
        assert (
            client.post(
                f"/api/v1/subscriptions/{subscription_id}/devices/reset",
                headers={"X-Admin-Key": "synthetic-admin-key"},
            ).json()["device_count"]
            == 0
        )
        assert client.get(path, headers={"X-HWID": "device-d"}).status_code == 200
    session.close()


def test_reset_clears_only_selected_subscription_and_historical_overage(
    session_factory, settings, engine
) -> None:
    service, _node_id, session = seeded_service(session_factory, "test-xhttp")
    first, first_token = service.create_user()
    second, second_token = service.create_user()
    with TestClient(create_app(settings, engine=engine)) as client:
        for token in (first_token, second_token):
            assert client.get(
                f"/subscription/{token}", headers={"X-HWID": "known"}
            ).status_code == 200
    with session_factory() as setup:
        old = setup.get(Subscription, first.id)
        assert old is not None
        old.device_limit_exceeded_at = utcnow()
        setup.add(
            SubscriptionDevice(subscription_id=first.id, hwid_digest="f" * 64)
        )
        setup.commit()
    with TestClient(create_app(settings, engine=engine)) as client:
        path = f"/api/v1/subscriptions/{first.id}/devices/reset"
        headers = {"X-Admin-Key": "synthetic-admin-key"}
        assert client.post(path, headers=headers).status_code == 200
        assert client.post(path, headers=headers).json()["device_count"] == 0
        usage = client.post(
            "/api/v1/subscriptions/device-usage",
            headers=headers,
            json={"subscription_ids": [first.id, second.id]},
        ).json()
        by_id = {row["subscription_id"]: row for row in usage}
        assert by_id[first.id]["device_count"] == 0
        assert by_id[first.id]["device_limit_exceeded_at"] is None
        assert by_id[second.id]["device_count"] == 1
        assert client.get(
            f"/subscription/{first_token}", headers={"X-HWID": "known"}
        ).status_code == 200
        assert client.get(
            f"/subscription/{second_token}", headers={"X-HWID": "known"}
        ).status_code == 200
    session.close()


def test_device_limit_is_per_family_subscription(settings, engine) -> None:
    settings = settings.model_copy(
        update={
            "family_api_key": SecretStr("family-test-key"),
            "subscription_public_url": "https://edge.example",
        }
    )
    with TestClient(create_app(settings, engine=engine)) as client:
        family_headers = {"X-Family-Key": "family-test-key", "X-Family-Admin-Id": "123"}
        tokens = []
        for label in ("mama", "papa"):
            created = client.post(
                "/api/v1/family/subscriptions",
                headers=family_headers,
                json={"label": label},
            )
            assert created.status_code == 201
            tokens.append(created.json()["subscription_url"].rsplit("/", 1)[1])
        for hwid in ("a", "b", "c"):
            assert (
                client.get(
                    f"/subscription/{tokens[0]}", headers={"X-HWID": hwid}
                ).status_code
                == 200
            )
        assert (
            client.get(
                f"/subscription/{tokens[0]}", headers={"X-HWID": "d"}
            ).status_code
            == 403
        )
        assert (
            client.get(
                f"/subscription/{tokens[1]}", headers={"X-HWID": "d"}
            ).status_code
            == 200
        )


def test_suspended_subscription_keeps_old_config_after_hwid_check(
    session_factory, settings, engine
) -> None:
    service, _node_id, session = seeded_service(session_factory, "test-xhttp")
    user, token = service.create_user()
    service.suspend_user(user.id)
    with TestClient(create_app(settings, engine=engine)) as client:
        path = f"/subscription/{token}"
        assert client.get(path).status_code == 428
        for hwid in ("a", "b", "c"):
            response = client.get(path, headers={"X-HWID": hwid})
            assert response.status_code == 200
            assert response.headers["X-Balagan-Subscription-Status"] == "suspended"
        assert client.get(path, headers={"X-HWID": "d"}).status_code == 403
    session.close()


def test_replica_node_can_request_admission_over_control_wss(
    settings, engine, session_factory
) -> None:
    settings = settings.model_copy(update={"subscription_replica_node_name": "msk1"})
    with session_factory() as session:
        core = CoreService(
            session,
            public_url=settings.public_url,
            config_cipher=ConfigCipher(TEST_FERNET_KEY),
        )
        node = core.register_node("msk1", pool="subscription-edge")
        assert node.role == "subscription_edge"
        core.update_capabilities(str(node.id), capability_payload("edge-grpc"))
        vpn_node = core.register_node("vpn-node")
        core.update_capabilities(str(vpn_node.id), capability_payload("vpn-grpc"))
        user, raw_token = core.create_user()
        node_id = node.id
        user_id = user.id
        vpn_node_id = vpn_node.id
    with TestClient(create_app(settings, engine=engine)) as client:
        with client.websocket_connect(
            "/control/v1/stream", headers={"x-balagan-node-id": str(node_id)}
        ) as websocket:
            websocket.send_json(
                envelope(
                    node_id=node_id,
                    message_type="hello",
                    payload={
                        "node_agent_version": "0.1.0",
                        "supported_api_versions": ["1.0"],
                        "preferred_api_version": "1.0",
                        "last_applied_revision": 0,
                    },
                )
            )
            assert websocket.receive_json()["type"] == "hello_ack"
            for hwid, expected in (
                ("a", "allowed"),
                ("b", "allowed"),
                ("c", "allowed"),
                ("d", "device_limit_reached"),
            ):
                request = envelope(
                    node_id=node_id,
                    message_type="subscription.access_request",
                    payload={"token_hash": token_hash(raw_token), "hwid": hwid},
                )
                websocket.send_json(request)
                response = websocket.receive_json()
                validate_control_message(response)
                assert response["type"] == "subscription.access_result"
                assert response["correlation_id"] == request["message_id"]
                assert response["payload"]["decision"] == expected
        assert (
            client.get(
                f"/subscription/{raw_token}", headers={"X-HWID": "a"}
            ).status_code
            == 200
        )
    with session_factory() as session:
        assert session.get(Subscription, user_id).device_blocked_at is None
        assert session.get(Subscription, user_id).device_limit_exceeded_at is None
        assert session.scalar(select(Command).where(Command.node_id == node_id)) is None
        assert session.scalar(
            select(Command).where(
                Command.node_id == vpn_node_id,
                Command.subscription_id == user_id,
                Command.command_type == "user.disable",
            )
        ) is None

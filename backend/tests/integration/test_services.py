from datetime import datetime, timedelta, timezone
from hashlib import md5

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings
from app.db.models import VpnClient, VpnNode
from app.db.repositories.payment_repo import PaymentRepository
from app.db.repositories.plan_repo import PlanRepository
from app.db.repositories.vpn_client_repo import VpnClientRepository
from app.db.repositories.vpn_node_repo import VpnNodeRepository
from app.domain.enums import JobOperation, PaymentStatus, SubscriptionStatus
from app.domain.exceptions import PlanNotFoundError, UserBannedError
from app.services.payment_service import PaymentService
from app.services.plan_service import PlanService
from app.services.provisioning_service import ProvisioningService
from app.services.subscription_service import SubscriptionService
from app.services.token_service import TokenService
from app.services.user_service import UserService


async def _make_node(session: AsyncSession, name: str) -> VpnNode:
    node = VpnNode(
        name=name,
        display_name=name,
        host="vpn.example.test",
        xray_port=443,
        panel_url="http://vpn.example.test:54321",
        panel_inbound_id=1,
        reality_pbk="test_pbk",
        reality_sid="test_sid",
    )
    return await VpnNodeRepository(session).save(node)


def _settings() -> Settings:
    return Settings(
        robokassa_merchant_login="balagan-test",
        robokassa_password1="password-1",
        robokassa_password2="password-2",
        robokassa_test_mode=True,
    )


async def test_user_service_upsert_and_ban(db_session: AsyncSession) -> None:
    service = UserService(db_session)
    user = await service.upsert(900001, "tim", "Tim")
    assert user.telegram_id == 900001
    assert not user.is_banned

    banned = await service.ban(user.id)
    assert banned.is_banned

    unbanned = await service.unban(user.id)
    assert not unbanned.is_banned


async def test_plan_service_get_by_code_raises_for_missing(
    db_session: AsyncSession,
) -> None:
    with pytest.raises(PlanNotFoundError):
        await PlanService(db_session).get_by_code("missing")


async def test_subscription_service_activate_and_extend(
    db_session: AsyncSession,
) -> None:
    user = await UserService(db_session).upsert(900002, None, None)
    plan = await PlanService(db_session).get_by_code("m1")

    service = SubscriptionService(db_session)
    subscription = await service.activate_or_extend(user.id, plan)
    first_expiry = subscription.expires_at

    extended = await service.activate_or_extend(user.id, plan)
    assert extended.id == subscription.id
    assert extended.status == SubscriptionStatus.ACTIVE
    assert extended.expires_at > first_expiry


async def test_provisioning_service_schedules_create_and_deduplicates_pending(
    db_session: AsyncSession,
) -> None:
    user = await UserService(db_session).upsert(900003, None, None)
    node = await _make_node(db_session, "svc-node-create")

    expires_at = datetime.now(tz=timezone.utc) + timedelta(days=30)
    service = ProvisioningService(db_session)
    jobs = await service.schedule_all_nodes(user.id, expires_at)
    duplicate = await service.schedule_all_nodes(user.id, expires_at)

    assert len(jobs) == 1
    assert duplicate == []
    assert jobs[0].node_id == node.id
    assert jobs[0].operation == JobOperation.CREATE
    assert jobs[0].payload["xray_email"] == f"{user.id}@balagan.vpn"
    assert jobs[0].payload["expires_at"] == expires_at.isoformat()


async def test_provisioning_service_schedules_update_for_existing_client(
    db_session: AsyncSession,
) -> None:
    user = await UserService(db_session).upsert(900004, None, None)
    node = await _make_node(db_session, "svc-node-update")
    client = await VpnClientRepository(db_session).save(
        VpnClient(
            user_id=user.id,
            node_id=node.id,
            xray_uuid="old-xray-uuid",
            xray_email=f"{user.id}@balagan.vpn",
            is_enabled=True,
        )
    )

    jobs = await ProvisioningService(db_session).schedule_all_nodes(
        user.id, datetime.now(tz=timezone.utc) + timedelta(days=30)
    )

    assert len(jobs) == 1
    assert jobs[0].operation == JobOperation.UPDATE_EXPIRY
    assert jobs[0].payload["vpn_client_id"] == str(client.id)


async def test_token_service_get_or_create_and_reissue(
    db_session: AsyncSession,
) -> None:
    user = await UserService(db_session).upsert(900005, None, None)
    service = TokenService(db_session)

    first = await service.get_or_create(user.id)
    same = await service.get_or_create(user.id)
    second = await service.revoke_and_reissue(user.id)

    assert same.id == first.id
    assert second.id != first.id
    assert second.is_active


async def test_payment_service_initiate_reuses_pending_payment(
    db_session: AsyncSession,
) -> None:
    user = await UserService(db_session).upsert(900006, None, None)
    service = PaymentService(db_session, settings=_settings())

    first = await service.initiate(user.telegram_id, "m1")
    second = await service.initiate(user.telegram_id, "m1")

    assert first["payment_id"] == second["payment_id"]
    assert "SignatureValue=" in str(first["payment_url"])


async def test_payment_service_initiate_rejects_banned_user(
    db_session: AsyncSession,
) -> None:
    user = await UserService(db_session).upsert(900007, None, None)
    await UserService(db_session).ban(user.id)

    with pytest.raises(UserBannedError):
        await PaymentService(db_session, settings=_settings()).initiate(
            user.telegram_id, "m1"
        )


async def test_payment_service_process_webhook_completes_payment(
    db_session: AsyncSession,
) -> None:
    settings = _settings()
    user = await UserService(db_session).upsert(900008, None, None)
    await _make_node(db_session, "svc-node-payment")
    initiated = await PaymentService(db_session, settings=settings).initiate(
        user.telegram_id, "m1"
    )
    inv_id = int(initiated["inv_id"])
    out_sum = "200.00"
    signature = md5(
        f"{out_sum}:{inv_id}:{settings.robokassa_password2}".encode()
    ).hexdigest().upper()

    result = await PaymentService(db_session, settings=settings).process_robokassa_webhook(
        out_sum=out_sum,
        inv_id=inv_id,
        signature=signature,
        raw_payload={"InvId": inv_id, "OutSum": out_sum},
    )

    payment = await PaymentRepository(db_session).get_by_inv_id(inv_id)
    subscription = await SubscriptionService(db_session).get_active(user.id)
    token = await TokenService(db_session).get_or_create(user.id)
    plan = await PlanRepository(db_session).get_by_code("m1")

    assert result == f"OK{inv_id}"
    assert payment.status == PaymentStatus.COMPLETED
    assert payment.subscription_id == subscription.id
    assert payment.plan_id == plan.id
    assert token.is_active

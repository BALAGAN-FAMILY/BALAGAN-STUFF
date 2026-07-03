import uuid
from datetime import datetime, timezone
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import SubscriptionToken
from app.db.repositories.subscription_repo import SubscriptionRepository
from app.db.repositories.subscription_token_repo import SubscriptionTokenRepository
from app.db.repositories.user_repo import UserRepository
from app.db.repositories.vpn_client_repo import VpnClientRepository
from app.db.repositories.vpn_node_repo import VpnNodeRepository
from app.domain.exceptions import NoActiveSubscriptionError, UserNotFoundError
from app.services._transaction import transaction


class TokenService:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session
        self._token_repo = SubscriptionTokenRepository(session)
        self._subscription_repo = SubscriptionRepository(session)
        self._user_repo = UserRepository(session)
        self._client_repo = VpnClientRepository(session)
        self._node_repo = VpnNodeRepository(session)

    async def get_or_create(self, user_id: uuid.UUID) -> SubscriptionToken:
        async with transaction(self._session):
            token = await self._token_repo.get_active_for_user(user_id)
            if token is not None:
                return token

            return await self._token_repo.save(
                SubscriptionToken(user_id=user_id, token=str(uuid.uuid4()))
            )

    async def revoke_and_reissue(self, user_id: uuid.UUID) -> SubscriptionToken:
        async with transaction(self._session):
            old = await self._token_repo.get_active_for_user(user_id)
            if old is not None:
                old.is_active = False
                old.revoked_at = datetime.now(tz=timezone.utc)
                await self._token_repo.save(old)

            return await self.get_or_create(user_id)

    async def get_or_create_for_telegram_id(self, telegram_id: int) -> SubscriptionToken:
        async with transaction(self._session):
            user = await self._user_repo.get_by_telegram_id(telegram_id)
            if user is None:
                raise UserNotFoundError(f"user telegram_id={telegram_id} not found")

            token = await self._token_repo.get_active_for_user(user.id)
            if token is not None:
                return token

            return await self._token_repo.save(
                SubscriptionToken(user_id=user.id, token=str(uuid.uuid4()))
            )

    async def revoke_and_reissue_for_telegram_id(self, telegram_id: int) -> SubscriptionToken:
        async with transaction(self._session):
            user = await self._user_repo.get_by_telegram_id(telegram_id)
            if user is None:
                raise UserNotFoundError(f"user telegram_id={telegram_id} not found")

            old = await self._token_repo.get_active_for_user(user.id)
            if old is not None:
                old.is_active = False
                old.revoked_at = datetime.now(tz=timezone.utc)
                await self._token_repo.save(old)

            return await self.get_or_create(user.id)

    async def get_bundle_data(self, token_value: str) -> dict[str, Any]:
        token = await self._token_repo.get_by_token_value(token_value)
        if token is None:
            raise UserNotFoundError("active subscription token not found")

        subscription = await self._subscription_repo.get_active_for_user(token.user_id)
        if subscription is None:
            raise NoActiveSubscriptionError("active subscription not found")

        clients = await self._client_repo.list_for_user(token.user_id)
        active_nodes = {node.id: node for node in await self._node_repo.list_active()}
        nodes: list[dict[str, Any]] = []
        for client in clients:
            if not client.is_enabled:
                continue
            node = active_nodes.get(client.node_id)
            if node is None:
                continue
            nodes.append(
                {
                    "display_name": node.display_name,
                    "host": node.host,
                    "xray_port": node.xray_port,
                    "reality_pbk": node.reality_pbk,
                    "reality_sid": node.reality_sid,
                    "reality_sni": node.reality_sni,
                    "reality_fp": node.reality_fp,
                    "flow": node.flow,
                    "xray_uuid": client.xray_uuid,
                }
            )

        return {
            "user_id": str(token.user_id),
            "expires_at": subscription.expires_at,
            "nodes": nodes,
        }

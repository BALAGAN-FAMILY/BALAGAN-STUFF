from __future__ import annotations

import hashlib
import hmac
import random
import re
import secrets
from collections import defaultdict
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import and_, delete, func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from .crypto import ConfigCipher
from .messages import envelope, timestamp
from .models import (
    AuditLog,
    ClientConfig,
    Command,
    CommandOutbox,
    IdempotencyRecord,
    InboundInstance,
    Node,
    NodeReport,
    Subscription,
    SubscriptionDevice,
    SubscriptionToken,
    TrafficCounter,
    User,
    UserAssignment,
    utcnow,
)
from .subscription_presentation import SubscriptionEntry

TERMINAL_COMMAND_STATES = frozenset({"succeeded", "failed", "expired"})
SUCCESS_EFFECTS = frozenset(
    {"applied", "disabled", "enabled", "deleted", "already_absent"}
)
VALID_ACCESS_TIERS = frozenset({"standard", "regions"})


class DomainError(RuntimeError):
    pass


class NotFound(DomainError):
    pass


class InvalidTransition(DomainError):
    pass


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


class CoreService:
    def __init__(
        self,
        session: Session,
        *,
        public_url: str,
        config_cipher: ConfigCipher,
        command_deadline_seconds: int = 3_600,
        device_hmac_key: bytes | None = None,
    ) -> None:
        self.session = session
        self.public_url = public_url.rstrip("/")
        self.config_cipher = config_cipher
        self.command_deadline_seconds = command_deadline_seconds
        self.device_hmac_key = device_hmac_key

    def authorize_device(self, token_digest: str, hwid: str | None) -> str:
        """Atomically admit existing HWIDs or register one within the limit."""
        if (
            not hwid
            or not hwid.strip()
            or len(hwid) > 256
            or any(ord(char) < 32 or ord(char) == 127 for char in hwid)
        ):
            return "hwid_required"
        if not re.fullmatch(r"[0-9a-f]{64}", token_digest):
            return "not_found"
        if self.device_hmac_key is None:
            raise RuntimeError("device HMAC key is required")
        token = self.session.scalar(
            select(SubscriptionToken).where(
                SubscriptionToken.token_hash == token_digest
            )
        )
        if token is None:
            return "not_found"
        user = self.session.scalar(
            select(Subscription)
            .where(Subscription.id == token.subscription_id)
            .with_for_update()
        )
        if user is None:
            return "gone"
        # Revocation may have committed while we waited for the subscription lock.
        self.session.refresh(token)
        if token.revoked_at is not None or user.status in {"deleting", "deleted"}:
            return "gone"
        retire_at = user.replacement_retire_at
        if (
            retire_at is not None
            and retire_at.replace(tzinfo=retire_at.tzinfo or UTC) <= utcnow()
        ):
            return "gone"
        if user.device_blocked_at is not None:
            return "blocked"
        if user.status not in {"active", "suspended"}:
            return "inactive"
        digest = hmac.new(
            self.device_hmac_key,
            b"balagan/subscription-hwid/v1\0"
            + str(user.id).encode()
            + b"\0"
            + hwid.strip().lower().encode(),
            hashlib.sha256,
        ).hexdigest()
        existing = self.session.scalar(
            select(SubscriptionDevice.id).where(
                SubscriptionDevice.subscription_id == user.id,
                SubscriptionDevice.hwid_digest == digest,
            )
        )
        if existing is not None:
            self.session.commit()
            return "allowed"
        count = (
            self.session.scalar(
                select(func.count(SubscriptionDevice.id)).where(
                    SubscriptionDevice.subscription_id == user.id
                )
            )
            or 0
        )
        if count >= user.device_limit:
            self.session.commit()
            return "device_limit_reached"
        self.session.add(
            SubscriptionDevice(subscription_id=user.id, hwid_digest=digest)
        )
        self.session.commit()
        return "allowed"

    def reset_subscription_devices(self, subscription_id: int) -> dict[str, int]:
        user = self._user(subscription_id, for_update=True)
        expiry = user.expires_at
        if user.status != "active" or (
            expiry is not None
            and expiry.replace(tzinfo=expiry.tzinfo or UTC) <= utcnow()
        ):
            raise InvalidTransition("only active subscriptions can reset devices")
        count = self.session.scalar(
            select(func.count(SubscriptionDevice.id)).where(
                SubscriptionDevice.subscription_id == user.id
            )
        ) or 0
        self.session.execute(
            delete(SubscriptionDevice).where(
                SubscriptionDevice.subscription_id == user.id
            )
        )
        user.device_limit_exceeded_at = None
        self._audit(
            "api",
            "subscription.devices_reset",
            "subscription",
            user.id,
            {"device_count": count},
            {"device_count": 0, "device_limit": user.device_limit},
        )
        self.session.commit()
        return {
            "subscription_id": user.id,
            "device_count": 0,
            "device_limit": user.device_limit,
        }

    def device_usage(self, subscription_ids: list[int]) -> list[dict[str, Any]]:
        ids = set(subscription_ids)
        if not ids or len(ids) > 100 or any(value <= 0 for value in ids):
            raise InvalidTransition("invalid subscription IDs")
        rows = self.session.execute(
            select(
                Subscription.id,
                Subscription.device_limit,
                Subscription.device_blocked_at,
                Subscription.device_limit_exceeded_at,
                func.count(SubscriptionDevice.id),
            )
            .outerjoin(
                SubscriptionDevice,
                SubscriptionDevice.subscription_id == Subscription.id,
            )
            .where(Subscription.id.in_(ids))
            .group_by(
                Subscription.id,
                Subscription.device_limit,
                Subscription.device_blocked_at,
                Subscription.device_limit_exceeded_at,
            )
        )
        return [
            {
                "subscription_id": subscription_id,
                "device_count": count,
                "device_limit": limit,
                "device_blocked": blocked_at is not None,
                "device_limit_exceeded": count > limit,
                "device_limit_exceeded_at": exceeded_at,
            }
            for subscription_id, limit, blocked_at, exceeded_at, count in rows
        ]

    def device_overages(self) -> list[dict[str, Any]]:
        """Return active violations without exposing raw HWIDs or tokens."""
        moment = utcnow()
        rows = self.session.execute(
            select(
                Subscription.id,
                User.telegram_id,
                Subscription.family_owner_telegram_id,
                Subscription.kind,
                Subscription.device_limit,
                Subscription.device_limit_exceeded_at,
                func.count(SubscriptionDevice.id),
            )
            .join(User, User.id == Subscription.user_id)
            .join(
                SubscriptionDevice,
                SubscriptionDevice.subscription_id == Subscription.id,
            )
            .where(
                Subscription.status == "active",
                or_(
                    Subscription.expires_at.is_(None), Subscription.expires_at > moment
                ),
                Subscription.replacement_retire_at.is_(None),
            )
            .group_by(
                Subscription.id,
                User.telegram_id,
                Subscription.family_owner_telegram_id,
                Subscription.kind,
                Subscription.device_limit,
                Subscription.device_limit_exceeded_at,
            )
            .having(func.count(SubscriptionDevice.id) > Subscription.device_limit)
            .order_by(Subscription.id)
        )
        result = []
        for (
            subscription_id,
            telegram_id,
            family_owner,
            kind,
            limit,
            exceeded_at,
            count,
        ) in rows:
            result.append(
                {
                    "subscription_id": subscription_id,
                    "telegram_id": telegram_id or family_owner,
                    "kind": kind,
                    "device_count": count,
                    "device_limit": limit,
                    "device_limit_exceeded_at": exceeded_at,
                }
            )
        return result

    def unblock_devices(self, user_id: int, *, reset_devices: bool) -> Subscription:
        user = self.session.scalar(
            select(Subscription).where(Subscription.id == user_id).with_for_update()
        )
        if user is None:
            raise NotFound("subscription not found")
        if user.device_blocked_at is None:
            raise InvalidTransition("subscription is not device-blocked")
        if reset_devices:
            user.devices.clear()
        user.device_blocked_at = None
        if user.status == "active":
            self._fanout(
                user,
                command_type="user.upsert",
                desired_status="active",
                user_payload={
                    "user_id": user.id,
                    "user_generation": user.generation,
                    "enabled": True,
                    "expires_at": (
                        timestamp(user.expires_at) if user.expires_at else None
                    ),
                    "labels": {},
                },
                eligibility=True,
            )
            for assignment, inbound in self.session.execute(
                select(UserAssignment, InboundInstance)
                .join(
                    InboundInstance,
                    UserAssignment.inbound_instance_id == InboundInstance.id,
                )
                .where(
                    UserAssignment.subscription_id == user.id,
                    UserAssignment.subscription_generation == user.generation,
                    UserAssignment.desired_status == "suspended",
                )
            ):
                if self._profile_allowed(user.access_tier, inbound.profile):
                    assignment.desired_status = "active"
                    if assignment.actual_status != "active":
                        assignment.actual_status = "pending"
        self._audit(
            "operator",
            "subscription.device_unblock",
            "subscription",
            user.id,
            None,
            {"reset_devices": reset_devices},
        )
        self.session.commit()
        return user

    def register_node(self, name: str, pool: str | None = None) -> Node:
        node = Node(name=name, pool=pool)
        self.session.add(node)
        self.session.flush()
        self._audit("operator", "node.register", "node", node.id, None, {"name": name})
        self.session.commit()
        return node

    def create_user(
        self,
        *,
        telegram_id: int | None = None,
        expires_at: datetime | None = None,
        access_tier: str = "regions",
        device_limit: int = 3,
        labels: dict[str, str] | None = None,
        idempotency_key: str | None = None,
        kind: str = "regular",
        family_label: str | None = None,
        family_owner_telegram_id: int | None = None,
    ) -> tuple[Subscription, str]:
        if kind == "family":
            self._family_actor(family_owner_telegram_id)
        invalid_family = kind == "family" and any(
            (
                family_label is None,
                expires_at is not None,
                access_tier != "regions",
                telegram_id is not None,
                device_limit != 3,
            )
        )
        if (
            kind not in {"regular", "family"}
            or type(device_limit) is not int
            or not 1 <= device_limit <= 10
            or (
                kind == "regular"
                and (family_label is not None or family_owner_telegram_id is not None)
            )
            or invalid_family
        ):
            raise InvalidTransition("invalid subscription kind or family policy")
        if idempotency_key is not None:
            if not 8 <= len(idempotency_key) <= 128:
                raise InvalidTransition("idempotency key length must be 8..128")
            previous = self.session.get(IdempotencyRecord, idempotency_key)
            if previous is not None:
                if previous.operation != "user.create":
                    raise InvalidTransition("idempotency key operation mismatch")
                return self._user(previous.subscription_id), self.config_cipher.decrypt(
                    previous.encrypted_token
                )
        normalized_expiry = self._future_expiry(expires_at) if expires_at else None
        normalized_tier = self._access_tier(access_tier)
        account = None
        if telegram_id is not None:
            account = self.session.scalar(
                select(User).where(User.telegram_id == telegram_id)
            )
        if account is None:
            account = User(telegram_id=telegram_id)
            self.session.add(account)
            self.session.flush()
        user = Subscription(
            user_id=account.id,
            status="active",
            generation=1,
            expires_at=normalized_expiry,
            access_tier=normalized_tier,
            kind=kind,
            device_limit=device_limit,
            family_label=family_label,
            family_owner_telegram_id=family_owner_telegram_id,
        )
        raw_token = secrets.token_urlsafe(32)
        user.token = SubscriptionToken(
            token_hash=token_hash(raw_token),
            encrypted_token=self.config_cipher.encrypt(raw_token),
            status="active",
        )
        self.session.add(user)
        self.session.flush()
        self._fanout(
            user,
            command_type="user.upsert",
            desired_status="active",
            user_payload={
                "user_id": user.id,
                "user_generation": user.generation,
                "enabled": True,
                "expires_at": (
                    timestamp(normalized_expiry) if normalized_expiry else None
                ),
                "labels": labels or {},
            },
            eligibility=True,
        )
        self._audit(
            f"family-admin:{family_owner_telegram_id}" if kind == "family" else "api",
            "user.create",
            "user",
            user.id,
            None,
            {"status": user.status},
        )
        if idempotency_key is not None:
            self.session.add(
                IdempotencyRecord(
                    key=idempotency_key,
                    operation="user.create",
                    subscription_id=user.id,
                    encrypted_token=self.config_cipher.encrypt(raw_token),
                )
            )
        self.session.commit()
        return user, raw_token

    def prepare_paid_reissue(
        self, subscription_id: int
    ) -> tuple[Subscription, Subscription, str]:
        """Create a replacement once, retaining the paid entitlement and old token."""
        old = self._user(subscription_id, for_update=True)
        if old.kind != "regular" or old.status != "active":
            raise InvalidTransition("only active paid subscriptions can be reissued")
        if old.replacement_subscription_id is not None:
            replacement = self._user(old.replacement_subscription_id)
            if replacement.token.encrypted_token is None:
                raise InvalidTransition("replacement token cannot be recovered")
            return (
                old,
                replacement,
                self.config_cipher.decrypt(replacement.token.encrypted_token),
            )
        expiry = old.expires_at
        if expiry is None or expiry.replace(
            tzinfo=expiry.tzinfo or UTC
        ) <= utcnow() + timedelta(minutes=5):
            raise InvalidTransition("at least five minutes must remain")
        replacement = Subscription(
            user_id=old.user_id,
            status="active",
            generation=1,
            access_tier=old.access_tier,
            kind="regular",
            expires_at=expiry,
            device_limit=old.device_limit,
        )
        raw_token = secrets.token_urlsafe(32)
        replacement.token = SubscriptionToken(
            token_hash=token_hash(raw_token),
            encrypted_token=self.config_cipher.encrypt(raw_token),
            status="active",
        )
        self.session.add(replacement)
        self.session.flush()
        old.replacement_subscription_id = replacement.id
        self._fanout(
            replacement,
            command_type="user.upsert",
            desired_status="active",
            user_payload={
                "user_id": replacement.id,
                "user_generation": replacement.generation,
                "enabled": True,
                "expires_at": timestamp(expiry),
                "labels": {},
            },
            eligibility=True,
        )
        self._audit(
            "admin",
            "subscription.reissue.prepare",
            "subscription",
            old.id,
            None,
            {"replacement_subscription_id": replacement.id},
        )
        self.session.commit()
        return old, replacement, raw_token

    def activate_paid_reissue(self, subscription_id: int) -> Subscription:
        """Start the five-minute grace after the replacement is fully published."""
        old = self._user(subscription_id, for_update=True)
        if old.replacement_subscription_id is None:
            raise InvalidTransition("replacement has not been prepared")
        if old.replacement_retire_at is not None:
            return old
        if old.status != "active":
            raise InvalidTransition("old subscription is no longer active")
        replacement = self._user(old.replacement_subscription_id)
        expiry = replacement.expires_at
        if expiry is None or expiry.replace(
            tzinfo=expiry.tzinfo or UTC
        ) <= utcnow() + timedelta(minutes=5):
            raise InvalidTransition("not enough paid time remains for grace")
        old.replacement_retire_at = utcnow() + timedelta(minutes=5)
        old.expires_at = old.replacement_retire_at
        self._audit(
            "admin",
            "subscription.reissue.activate",
            "subscription",
            old.id,
            None,
            {
                "replacement_subscription_id": old.replacement_subscription_id,
                "retire_at": old.replacement_retire_at.isoformat(),
            },
        )
        self.session.commit()
        return old

    def cancel_paid_reissue(self, subscription_id: int) -> Subscription:
        old = self._user(subscription_id, for_update=True)
        if old.replacement_subscription_id is None:
            return old
        if old.replacement_retire_at is not None:
            raise InvalidTransition("activated replacement cannot be cancelled")
        replacement = self._user(old.replacement_subscription_id, for_update=True)
        replacement.status = "deleting"
        replacement.token.status = "revoked"
        replacement.token.revoked_at = utcnow()
        self._fanout(
            replacement,
            command_type="user.delete",
            desired_status="deleted",
            existing_only=True,
            tombstone_generation=True,
        )
        self._finalize_deleted_if_complete(replacement)
        self._audit(
            "reissue",
            "subscription.reissue.cancel",
            "subscription",
            old.id,
            None,
            {"replacement_subscription_id": replacement.id},
        )
        old.replacement_subscription_id = None
        self.session.commit()
        return old

    def retire_replaced_subscriptions(self, now: datetime | None = None) -> int:
        moment = now or utcnow()
        candidates = self.session.scalars(
            select(Subscription.id).where(
                Subscription.replacement_retire_at.is_not(None),
                Subscription.replacement_retire_at <= moment,
            )
        ).all()
        retired = 0
        for subscription_id in candidates:
            old = self._user(subscription_id, for_update=True)
            if old.token.revoked_at is not None:
                continue
            if old.status == "active":
                old.status = "suspended"
                old.suspended_at = moment
                old.deletion_due_at = moment + timedelta(days=30)
                self._fanout(
                    old,
                    command_type="user.disable",
                    desired_status="suspended",
                    existing_only=True,
                )
            old.token.status = "revoked"
            old.token.revoked_at = moment
            self._audit(
                "reissue",
                "subscription.reissue.retire",
                "subscription",
                old.id,
                None,
                {"replacement_subscription_id": old.replacement_subscription_id},
            )
            retired += 1
        self.session.commit()
        return retired

    @staticmethod
    def _family_actor(actor_telegram_id: int | None) -> int:
        if type(actor_telegram_id) is not int or not 0 < actor_telegram_id <= 2**63 - 1:
            raise InvalidTransition("family actor must be a positive Telegram ID")
        return actor_telegram_id

    def create_family_subscription(
        self, label: str, *, actor_telegram_id: int
    ) -> tuple[Subscription, str]:
        actor_telegram_id = self._family_actor(actor_telegram_id)
        normalized = label.strip().casefold()
        if not re.fullmatch(r"[\w-]{1,80}", normalized):
            raise InvalidTransition("family label must be 1..80 letters, digits or _-")
        existing = self.session.scalar(
            select(Subscription).where(
                Subscription.kind == "family",
                Subscription.family_label == normalized,
                Subscription.family_owner_telegram_id == actor_telegram_id,
                Subscription.status == "active",
            )
        )
        if existing is not None:
            raise InvalidTransition("active family label already exists")
        try:
            return self.create_user(
                kind="family",
                family_label=normalized,
                family_owner_telegram_id=actor_telegram_id,
            )
        except IntegrityError:
            self.session.rollback()
            duplicate = self.session.scalar(
                select(Subscription.id).where(
                    Subscription.kind == "family",
                    Subscription.family_label == normalized,
                    Subscription.family_owner_telegram_id == actor_telegram_id,
                    Subscription.status == "active",
                )
            )
            if duplicate is not None:
                raise InvalidTransition("active family label already exists") from None
            raise

    def family_subscriptions(self, *, actor_telegram_id: int) -> list[Subscription]:
        actor_telegram_id = self._family_actor(actor_telegram_id)
        return list(
            self.session.scalars(
                select(Subscription)
                .where(
                    Subscription.kind == "family",
                    Subscription.family_owner_telegram_id == actor_telegram_id,
                )
                .order_by(Subscription.id)
            )
        )

    def get_family_subscription(
        self, subscription_id: int, *, actor_telegram_id: int
    ) -> Subscription:
        actor_telegram_id = self._family_actor(actor_telegram_id)
        user = self.session.scalar(
            select(Subscription).where(
                Subscription.id == subscription_id,
                Subscription.kind == "family",
                Subscription.family_owner_telegram_id == actor_telegram_id,
            )
        )
        if user is None:
            raise NotFound("family subscription not found")
        return user

    def revoke_family_subscription(
        self, subscription_id: int, *, actor_telegram_id: int
    ) -> Subscription:
        user = self.get_family_subscription(
            subscription_id, actor_telegram_id=actor_telegram_id
        )
        user = self._user(user.id, for_update=True)
        if user.status in {"deleting", "deleted"}:
            return user
        before = {"status": user.status}
        user.status = "deleting"
        user.token.status = "revoked"
        user.token.revoked_at = utcnow()
        self._fanout(
            user,
            command_type="user.delete",
            desired_status="deleted",
            existing_only=True,
            tombstone_generation=True,
        )
        self._finalize_deleted_if_complete(user)
        self._audit(
            f"family-admin:{actor_telegram_id}",
            "family.revoke",
            "subscription",
            user.id,
            before,
            {"status": user.status},
        )
        self.session.commit()
        return user

    def get_user_by_telegram_id(self, telegram_id: int) -> Subscription:
        user = self.session.scalar(
            select(Subscription)
            .join(User, Subscription.user_id == User.id)
            .where(User.telegram_id == telegram_id)
            .order_by(Subscription.id.desc())
            .limit(1)
        )
        if user is None:
            raise NotFound("user not found")
        return user

    def set_entitlement(
        self,
        user_id: int,
        *,
        expires_at: datetime,
        access_tier: str = "regions",
        labels: dict[str, str] | None = None,
    ) -> Subscription:
        user = self._user(user_id, for_update=True)
        if user.kind == "family":
            raise InvalidTransition("family subscriptions have no paid entitlement")
        if user.replacement_subscription_id is not None:
            raise InvalidTransition("replaced subscription cannot be renewed")
        if user.status in {"deleting", "deleted"}:
            raise InvalidTransition(f"cannot renew user in {user.status}")
        normalized_expiry = self._future_expiry(expires_at)
        normalized_tier = self._access_tier(access_tier)
        if (
            user.status == "active"
            and user.expires_at == normalized_expiry
            and user.access_tier == normalized_tier
        ):
            return user

        before = {
            "status": user.status,
            "expires_at": timestamp(user.expires_at) if user.expires_at else None,
            "access_tier": user.access_tier,
        }
        tier_changed = user.access_tier != normalized_tier
        user.status = "active"
        user.expires_at = normalized_expiry
        user.access_tier = normalized_tier
        user.suspended_at = None
        user.deletion_due_at = None
        user.token.status = "active"
        if tier_changed:
            self._fanout(
                user,
                command_type="user.delete",
                desired_status="deleted",
                eligibility=False,
                existing_only=True,
                tombstone_generation=False,
            )
        self._fanout(
            user,
            command_type="user.upsert",
            desired_status="active",
            user_payload={
                "user_id": user.id,
                "user_generation": user.generation,
                "enabled": True,
                "expires_at": timestamp(normalized_expiry),
                "labels": labels or {},
            },
            eligibility=True,
        )
        self._audit(
            "api",
            "user.entitlement.set",
            "user",
            user.id,
            before,
            {
                "status": user.status,
                "expires_at": timestamp(normalized_expiry),
                "access_tier": user.access_tier,
            },
        )
        self.session.commit()
        return user

    def suspend_user(self, user_id: int, now: datetime | None = None) -> Subscription:
        user = self._user(user_id, for_update=True)
        if user.status == "suspended":
            return user
        if user.status != "active":
            raise InvalidTransition(f"cannot suspend user in {user.status}")
        moment = now or utcnow()
        before = {"status": user.status}
        user.status = "suspended"
        user.suspended_at = moment
        user.deletion_due_at = moment + timedelta(days=30)
        user.token.status = "suspended"
        self._fanout(
            user,
            command_type="user.disable",
            desired_status="suspended",
            existing_only=True,
        )
        self._audit(
            "api", "user.suspend", "user", user.id, before, {"status": user.status}
        )
        self.session.commit()
        return user

    def enable_user(self, user_id: int) -> Subscription:
        user = self._user(user_id, for_update=True)
        if user.device_blocked_at is not None:
            raise InvalidTransition("subscription is device-blocked")
        if user.status == "active":
            return user
        if user.status != "suspended":
            raise InvalidTransition(f"cannot enable user in {user.status}")
        before = {"status": user.status}
        user.status = "active"
        user.suspended_at = None
        user.deletion_due_at = None
        user.token.status = "active"
        self._fanout(
            user,
            command_type="user.enable",
            desired_status="active",
            eligibility=True,
        )
        self._audit(
            "api", "user.enable", "user", user.id, before, {"status": user.status}
        )
        self.session.commit()
        return user

    def refresh_user_configs(self, user_id: int) -> Subscription:
        user = self.queue_refresh_user_configs(user_id)
        self.session.commit()
        return user

    def queue_refresh_user_configs(
        self, user_id: int, *, command_ids: list[int] | None = None
    ) -> Subscription:
        user = self._user(user_id, for_update=True)
        if user.status != "active" or user.device_blocked_at is not None:
            raise InvalidTransition("only active users can refresh client configs")
        self._fanout(
            user,
            command_type="user.upsert",
            desired_status="active",
            user_payload={
                "user_id": user.id,
                "user_generation": user.generation,
                "enabled": True,
                "expires_at": timestamp(user.expires_at) if user.expires_at else None,
                "labels": {},
            },
            eligibility=True,
            command_ids=command_ids,
        )
        self._audit(
            "api",
            "user.refresh_configs",
            "user",
            user.id,
            None,
            {"status": user.status},
        )
        return user

    def refresh_active_user_configs(self) -> int:
        users = self.session.scalars(
            select(Subscription)
            .where(
                Subscription.status == "active",
                Subscription.device_blocked_at.is_(None),
            )
            .order_by(Subscription.id)
        ).all()
        queued = 0
        for user in users:
            user = self._user(user.id, for_update=True)
            if user.status != "active" or user.device_blocked_at is not None:
                continue
            self._fanout(
                user,
                command_type="user.upsert",
                desired_status="active",
                user_payload={
                    "user_id": user.id,
                    "user_generation": user.generation,
                    "enabled": True,
                    "expires_at": (
                        timestamp(user.expires_at) if user.expires_at else None
                    ),
                    "labels": {},
                },
                eligibility=True,
            )
            self._audit(
                "operator",
                "user.refresh_configs",
                "user",
                user.id,
                None,
                {"status": user.status, "scope": "bulk-active"},
            )
            queued += 1
        self.session.commit()
        return queued

    def mark_due_users_deleting(self, now: datetime | None = None) -> int:
        moment = now or utcnow()
        users = self.session.scalars(
            select(Subscription).where(
                Subscription.status == "suspended",
                Subscription.deletion_due_at.is_not(None),
                Subscription.deletion_due_at <= moment,
            )
        ).all()
        deleted = 0
        for user in users:
            user = self._user(user.id, for_update=True)
            deletion_due_at = user.deletion_due_at
            if deletion_due_at is not None and deletion_due_at.tzinfo is None:
                deletion_due_at = deletion_due_at.replace(tzinfo=UTC)
            if (
                user.status != "suspended"
                or deletion_due_at is None
                or deletion_due_at > moment
            ):
                continue
            user.status = "deleting"
            self._fanout(
                user,
                command_type="user.delete",
                desired_status="deleted",
                existing_only=True,
                tombstone_generation=True,
            )
            self._audit(
                "retention",
                "user.delete.request",
                "user",
                user.id,
                {"status": "suspended"},
                {"status": "deleting"},
            )
            self._finalize_deleted_if_complete(user)
            deleted += 1
        self.session.commit()
        return deleted

    def suspend_expired_users(self, now: datetime | None = None) -> int:
        moment = now or utcnow()
        users = self.session.scalars(
            select(Subscription).where(
                Subscription.status == "active",
                Subscription.expires_at.is_not(None),
                Subscription.expires_at <= moment,
            )
        ).all()
        suspended = 0
        for user in users:
            user = self._user(user.id, for_update=True)
            expires_at = user.expires_at
            if expires_at is not None and expires_at.tzinfo is None:
                expires_at = expires_at.replace(tzinfo=UTC)
            if user.status != "active" or expires_at is None or expires_at > moment:
                continue
            self.suspend_user(user.id, now=moment)
            suspended += 1
        return suspended

    def force_delete_user(self, user_id: int) -> Subscription:
        user = self._user(user_id, for_update=True)
        if user.status == "deleted":
            return user
        if user.status not in {"suspended", "deleting"}:
            raise InvalidTransition("user must be suspended before final deletion")
        user.status = "deleting"
        self._fanout(
            user,
            command_type="user.delete",
            desired_status="deleted",
            existing_only=True,
            tombstone_generation=True,
        )
        self._finalize_deleted_if_complete(user)
        self.session.commit()
        return user

    def update_capabilities(self, node_id: str, payload: dict[str, Any]) -> None:
        node = self._node(node_id)
        locked_node = self.session.scalar(
            select(Node).where(Node.id == node.id).with_for_update()
        )
        if locked_node is not None:
            node = locked_node
        sequence = int(payload.get("sequence", 0))
        report = self.session.scalar(
            select(NodeReport).where(
                NodeReport.node_id == node.id,
                NodeReport.report_type == "capability_report",
            )
        )
        if report is not None and sequence < report.sequence:
            return
        if report is None:
            report = NodeReport(
                node_id=node.id,
                report_type="capability_report",
                sequence=sequence,
                payload=payload,
            )
            self.session.add(report)
        else:
            report.sequence = sequence
            report.payload = payload
            report.observed_at = utcnow()
        report.report_hash = payload.get("capability_hash")
        node.capability_hash = payload.get("capability_hash")
        node.capabilities = payload
        node.last_seen = utcnow()

        existing = {
            item.instance_id: item
            for item in self.session.scalars(
                select(InboundInstance).where(InboundInstance.node_id == node.id)
            )
        }
        ready_inbounds: list[int] = []
        seen: set[str] = set()
        next_order_id = (
            self.session.scalar(select(func.max(InboundInstance.order_id))) or 0
        )
        for raw in payload.get("inbound_instances", []):
            instance_id = str(raw["instance_id"])
            seen.add(instance_id)
            inbound = existing.get(instance_id)
            if inbound is None:
                inbound = InboundInstance(
                    node_id=node.id,
                    instance_id=instance_id,
                    order_id=next_order_id + 1,
                    inbound_type=str(raw["inbound_type"]),
                    profile=str(raw["profile"]),
                    adapter=str(raw["adapter"]),
                    name="",
                    status=True,
                    runtime_status=str(raw["status"]),
                )
                self.session.add(inbound)
                next_order_id += 1
            inbound.inbound_type = str(raw["inbound_type"])
            inbound.profile = str(raw["profile"])
            inbound.adapter = str(raw["adapter"])
            # The database is the source of truth for the presentation name.
            # Node reports may provide an initial name, but must not overwrite
            # a name that was edited by an operator in the control plane DB.
            reported_name = raw.get("name")
            if not inbound.name and reported_name:
                inbound.name = str(reported_name)
            inbound.runtime_status = str(raw["status"])
            inbound.operations = list(raw.get("operations", []))
            inbound.manifest = dict(raw)
            if (
                inbound.runtime_status == "ready"
                and "user.create" in inbound.operations
            ):
                self.session.flush()
                ready_inbounds.append(inbound.id)
        for instance_id, inbound in existing.items():
            if instance_id not in seen:
                inbound.runtime_status = "offline"
        self.session.flush()
        self.session.commit()
        # Repeated reports repair a crash after persisting capability state.
        for inbound_id in ready_inbounds:
            self._fanout_new_inbound(node.id, inbound_id)

    def update_node_report(
        self, node_id: str, report_type: str, payload: dict[str, Any]
    ) -> None:
        node = self._node(node_id)
        sequence = int(payload.get("sequence", 0))
        report = self.session.scalar(
            select(NodeReport).where(
                NodeReport.node_id == node.id, NodeReport.report_type == report_type
            )
        )
        if report is not None and sequence and sequence < report.sequence:
            return
        if report is None:
            report = NodeReport(
                node_id=node.id,
                report_type=report_type,
                sequence=sequence,
                payload=payload,
            )
            self.session.add(report)
        else:
            report.sequence = sequence
            report.payload = payload
            report.observed_at = utcnow()
        node.last_seen = utcnow()
        if report_type == "heartbeat":
            node.applied_revision = max(
                node.applied_revision, int(payload.get("applied_revision", 0))
            )
        elif report_type == "version_report":
            node.versions = payload
        self.session.commit()

    def update_traffic_report(self, node_id: str, payload: dict[str, Any]) -> None:
        node = self._node(node_id)
        sequence = int(payload.get("sequence", 0))
        counter_epoch = str(payload.get("counter_epoch") or "")
        if sequence < 1:
            raise InvalidTransition("traffic report sequence must be positive")
        if not counter_epoch:
            raise InvalidTransition("traffic report counter_epoch is required")
        report = self.session.scalar(
            select(NodeReport).where(
                NodeReport.node_id == node.id,
                NodeReport.report_type == "traffic_report",
            )
        )
        if (
            report is not None
            and report.payload.get("counter_epoch") == counter_epoch
            and sequence <= report.sequence
        ):
            return

        inbounds = {
            inbound.instance_id: inbound
            for inbound in self.session.scalars(
                select(InboundInstance).where(InboundInstance.node_id == node.id)
            ).all()
        }
        seen: set[tuple[str, str]] = set()
        for raw in payload.get("samples") or []:
            if not isinstance(raw, dict):
                continue
            instance_id = raw.get("inbound_instance_id")
            user_id = raw.get("user_id")
            upload = raw.get("upload_bytes")
            download = raw.get("download_bytes")
            try:
                database_user_id = int(user_id)
            except (TypeError, ValueError):
                continue
            key = (str(instance_id), str(database_user_id))
            inbound = inbounds.get(str(instance_id))
            assignment = (
                self.session.scalar(
                    select(UserAssignment.id).where(
                        UserAssignment.subscription_id == database_user_id,
                        UserAssignment.inbound_instance_id == inbound.id,
                        UserAssignment.actual_status != "deleted",
                    )
                )
                if inbound is not None
                else None
            )
            if (
                key in seen
                or inbound is None
                or assignment is None
                or not isinstance(upload, int)
                or isinstance(upload, bool)
                or upload < 0
                or not isinstance(download, int)
                or isinstance(download, bool)
                or download < 0
            ):
                continue
            seen.add(key)
            counter = self.session.scalar(
                select(TrafficCounter).where(
                    TrafficCounter.subscription_id == database_user_id,
                    TrafficCounter.inbound_instance_id == inbound.id,
                )
            )
            if counter is None:
                counter = TrafficCounter(
                    subscription_id=database_user_id,
                    inbound_instance_id=inbound.id,
                    last_upload_bytes=upload,
                    last_download_bytes=download,
                    upload_bytes=upload,
                    download_bytes=download,
                )
                self.session.add(counter)
            else:
                counter.upload_bytes += (
                    upload - counter.last_upload_bytes
                    if upload >= counter.last_upload_bytes
                    else upload
                )
                counter.download_bytes += (
                    download - counter.last_download_bytes
                    if download >= counter.last_download_bytes
                    else download
                )
                counter.last_upload_bytes = upload
                counter.last_download_bytes = download

        if report is None:
            self.session.add(
                NodeReport(
                    node_id=node.id,
                    report_type="traffic_report",
                    sequence=sequence,
                    payload=payload,
                )
            )
        else:
            report.sequence = sequence
            report.payload = payload
            report.observed_at = utcnow()
        node.last_seen = utcnow()
        self.session.commit()

    def user_traffic(self, user_id: str) -> tuple[int, int]:
        rows = self.session.execute(
            select(TrafficCounter.upload_bytes, TrafficCounter.download_bytes).where(
                TrafficCounter.subscription_id == user_id
            )
        ).all()
        return sum(row.upload_bytes for row in rows), sum(
            row.download_bytes for row in rows
        )

    def mark_stale_nodes_offline(
        self, *, now: datetime | None = None, offline_after_seconds: int = 90
    ) -> int:
        cutoff = (now or utcnow()) - timedelta(seconds=offline_after_seconds)
        nodes = self.session.scalars(
            select(Node).where(
                Node.connected.is_(True),
                or_(Node.last_seen.is_(None), Node.last_seen < cutoff),
            )
        ).all()
        for node in nodes:
            node.connected = False
        self.session.commit()
        return len(nodes)

    def accept_command_ack(self, node_id: str, payload: dict[str, Any]) -> None:
        try:
            command_id = int(payload.get("command_id"))
        except (TypeError, ValueError):
            raise NotFound("command not found for node") from None
        command = self.session.get(Command, command_id)
        if command is None or command.node_id != int(node_id):
            raise NotFound("command not found for node")
        if (
            payload.get("status") == "accepted"
            and command.status not in TERMINAL_COMMAND_STATES
        ):
            command.status = "accepted"
        elif payload.get("status") == "rejected":
            command.status = "failed"
            command.result = payload
        self.session.commit()

    def apply_command_result(self, node_id: str, payload: dict[str, Any]) -> Command:
        try:
            command_id = int(payload.get("command_id"))
        except (TypeError, ValueError):
            raise NotFound("command not found for node") from None
        command = self.session.get(Command, command_id)
        if command is None or command.node_id != int(node_id):
            raise NotFound("command not found for node")
        if command.status in TERMINAL_COMMAND_STATES and command.result is not None:
            return command
        command.result = payload
        command.status = str(payload["status"])
        applied_revision = payload.get("applied_revision")
        node = self._node(node_id)
        if isinstance(applied_revision, int):
            node.applied_revision = max(node.applied_revision, applied_revision)
        outbox = self.session.scalar(
            select(CommandOutbox).where(CommandOutbox.command_id == command.id)
        )
        if outbox is not None:
            outbox.status = "completed"

        assignments: dict[str, UserAssignment] = {}
        if command.subscription_id is not None:
            for assignment, inbound in self.session.execute(
                select(UserAssignment, InboundInstance)
                .join(
                    InboundInstance,
                    UserAssignment.inbound_instance_id == InboundInstance.id,
                )
                .where(
                    UserAssignment.subscription_id == command.subscription_id,
                    UserAssignment.subscription_generation
                    == command.subscription_generation,
                    InboundInstance.node_id == node.id,
                )
                .with_for_update(of=UserAssignment)
                .execution_options(populate_existing=True)
            ):
                if command.desired_revision >= assignment.desired_revision:
                    assignments[inbound.instance_id] = assignment

        targets = command.payload.get("payload", {}).get(
            "target_inbound_instance_ids", []
        )
        if (
            command.command_type.startswith("user.")
            and targets
            and not set(targets).intersection(assignments)
        ):
            # Retire obsolete retries, but never turn their effects into current state.
            command.status = "succeeded"

        for effect in payload.get("effects", []):
            if effect.get("superseded") is True:
                assignments.pop(str(effect.get("inbound_instance_id")), None)
                continue
            assignment = assignments.get(str(effect.get("inbound_instance_id")))
            if assignment is None:
                continue
            status = str(effect.get("status"))
            assignment.last_attempt_at = utcnow()
            assignment.last_error = effect.get("error")
            assignment.actual_status = (
                self._actual_status(command.command_type, status)
                if status in SUCCESS_EFFECTS
                else status
            )
            if assignment.actual_status == "deleted":
                for config in self.session.scalars(
                    select(ClientConfig).where(
                        ClientConfig.assignment_id == assignment.id,
                        ClientConfig.published.is_(True),
                    )
                ):
                    config.published = False
        for item in payload.get("client_configs", []):
            assignment = assignments.get(str(item.get("inbound_instance_id")))
            if assignment is None or assignment.actual_status != "active":
                continue
            current = self.session.scalar(
                select(ClientConfig).where(
                    ClientConfig.assignment_id == assignment.id,
                    ClientConfig.content_hash == item["content_hash"],
                )
            )
            if current is None:
                for previous in self.session.scalars(
                    select(ClientConfig).where(
                        ClientConfig.assignment_id == assignment.id,
                        ClientConfig.published.is_(True),
                    )
                ):
                    previous.published = False
                current = ClientConfig(
                    assignment_id=assignment.id,
                    config_type=str(item["config_type"]),
                    media_type=str(item["media_type"]),
                    content=self.config_cipher.encrypt(str(item["content"])),
                    content_hash=str(item["content_hash"]),
                    produced_revision=command.desired_revision,
                    published=True,
                )
                self.session.add(current)

        if (
            command.command_type in {"user.upsert", "user.enable"}
            and command.subscription_id
        ):
            subscription = self._user(command.subscription_id, for_update=True)
            if subscription.device_blocked_at is not None:
                self._fanout(
                    subscription,
                    command_type="user.disable",
                    desired_status="suspended",
                    existing_only=True,
                )

        if command.status == "retrying":
            delay = self._retry_delay(command.attempt_count)
            command.available_at = utcnow() + timedelta(seconds=delay)
            if outbox is not None:
                outbox.status = "pending"
                outbox.available_at = command.available_at
        if command.command_type == "user.delete" and command.subscription_id:
            self._finalize_deleted_if_complete(self._user(command.subscription_id))
        self.session.commit()
        return command

    def subscription_contents(self, raw_token: str) -> tuple[Subscription, list[str]]:
        user, entries = self.subscription_entries(raw_token)
        return user, [entry.content for entry in entries]

    def subscription_entries(
        self, raw_token: str
    ) -> tuple[Subscription, list[SubscriptionEntry]]:
        user = self.subscription_user(raw_token)
        return user, self.subscription_entries_for_user(user)

    def subscription_user(self, raw_token: str) -> Subscription:
        token = self.session.scalar(
            select(SubscriptionToken).where(
                SubscriptionToken.token_hash == token_hash(raw_token)
            )
        )
        if token is None:
            raise NotFound("subscription not found")
        user = self._user(token.subscription_id)
        if token.revoked_at is not None or user.status == "deleted":
            raise InvalidTransition("subscription gone")
        return user

    def subscription_entries_for_user(
        self, user: Subscription
    ) -> list[SubscriptionEntry]:
        rows = self.session.execute(
            select(
                ClientConfig.content,
                Node.name,
                InboundInstance.instance_id,
                InboundInstance.profile,
                InboundInstance.name,
            )
            .join(UserAssignment, ClientConfig.assignment_id == UserAssignment.id)
            .join(
                InboundInstance,
                UserAssignment.inbound_instance_id == InboundInstance.id,
            )
            .join(Node, InboundInstance.node_id == Node.id)
            .where(
                UserAssignment.subscription_id == user.id,
                UserAssignment.subscription_generation == user.generation,
                ClientConfig.published.is_(True),
                InboundInstance.status.is_(True),
                or_(Node.pool.is_(None), Node.pool != "subscription-edge"),
            )
            .order_by(
                InboundInstance.order_id,
                InboundInstance.name,
                ClientConfig.id,
                Node.name,
                InboundInstance.instance_id,
            )
        ).all()
        return [
            SubscriptionEntry(
                content=self.config_cipher.decrypt(content),
                node_name=node_name,
                instance_id=instance_id,
                profile=profile,
                name=name,
            )
            for content, node_name, instance_id, profile, name in rows
            if self._profile_allowed(user.access_tier, profile)
        ]

    def desired_state(self, node_id: str) -> dict[str, Any]:
        node = self._node(node_id)
        rows = self.session.execute(
            select(UserAssignment, InboundInstance)
            .join(
                InboundInstance,
                UserAssignment.inbound_instance_id == InboundInstance.id,
            )
            .where(InboundInstance.node_id == node.id)
        ).all()
        return {
            "node_id": node.id,
            "desired_revision": node.desired_revision,
            "assignments": [
                {
                    "assignment_id": assignment.id,
                    "user_id": assignment.subscription_id,
                    "user_generation": assignment.subscription_generation,
                    "inbound_instance_id": inbound.instance_id,
                    "desired_status": assignment.desired_status,
                    "desired_revision": assignment.desired_revision,
                }
                for assignment, inbound in rows
            ],
        }

    def reconcile(self, now: datetime | None = None) -> int:
        moment = now or utcnow()
        assignments = self.session.execute(
            select(UserAssignment, InboundInstance, Subscription)
            .join(
                InboundInstance,
                UserAssignment.inbound_instance_id == InboundInstance.id,
            )
            .join(
                Subscription,
                UserAssignment.subscription_id == Subscription.id,
            )
            .join(Node, InboundInstance.node_id == Node.id)
            .where(
                InboundInstance.runtime_status == "ready",
                or_(Node.pool.is_(None), Node.pool != "subscription-edge"),
                or_(
                    UserAssignment.actual_status.in_(["pending", "retrying", "failed"]),
                    and_(
                        Subscription.device_blocked_at.is_not(None),
                        or_(
                            UserAssignment.desired_status != "suspended",
                            UserAssignment.actual_status != "suspended",
                        ),
                    ),
                    and_(
                        UserAssignment.actual_status != UserAssignment.desired_status,
                        UserAssignment.updated_at <= moment - timedelta(hours=6),
                    ),
                ),
            )
        ).all()
        grouped: dict[
            tuple[str, str, int, str], list[tuple[UserAssignment, InboundInstance]]
        ] = defaultdict(list)
        for assignment, inbound, user in assignments:
            if (
                user.device_blocked_at is not None
                and assignment.desired_status == "active"
            ):
                assignment.desired_status = "suspended"
            command_type = {
                "active": "user.enable"
                if assignment.actual_status == "suspended"
                else "user.upsert",
                "suspended": "user.disable",
                "deleted": "user.delete",
            }.get(assignment.desired_status)
            if command_type:
                grouped[
                    (inbound.node_id, user.id, user.generation, command_type)
                ].append((assignment, inbound))
        for (node_id, user_id, generation, command_type), items in grouped.items():
            node = self._node(node_id)
            current_user = self._user(user_id, for_update=True)
            if current_user.device_blocked_at is not None:
                command_type = "user.disable"
                for assignment, _ in items:
                    assignment.desired_status = "suspended"
            node.desired_revision += 1
            targets = [inbound.instance_id for _, inbound in items]
            for assignment, _ in items:
                assignment.desired_revision = node.desired_revision
            user_payload = None
            if command_type == "user.upsert":
                user_payload = {
                    "user_id": user_id,
                    "user_generation": generation,
                    "enabled": True,
                    "expires_at": (
                        timestamp(current_user.expires_at)
                        if current_user.expires_at
                        else None
                    ),
                    "labels": {},
                }
            self._queue_command(
                node,
                current_user,
                command_type,
                targets,
                user_payload,
                tombstone_generation=(
                    command_type == "user.delete"
                    and current_user.status in {"deleting", "deleted"}
                ),
            )
        self.session.commit()
        return len(grouped)

    def _fanout(
        self,
        user: Subscription,
        *,
        command_type: str,
        desired_status: str,
        user_payload: dict[str, Any] | None = None,
        eligibility: bool | None = None,
        existing_only: bool = False,
        tombstone_generation: bool = False,
        command_ids: list[int] | None = None,
    ) -> None:
        if user.device_blocked_at is not None and command_type in {
            "user.upsert",
            "user.enable",
        }:
            return
        nodes = self.session.scalars(
            select(Node).where(
                Node.status == "active",
                or_(Node.pool.is_(None), Node.pool != "subscription-edge"),
            )
        ).all()
        for node in nodes:
            required_operation = {
                "user.upsert": "user.create",
                "user.disable": "user.disable",
                "user.enable": "user.enable",
                "user.delete": "user.delete",
            }[command_type]
            inbounds = self.session.scalars(
                select(InboundInstance).where(
                    InboundInstance.node_id == node.id,
                    InboundInstance.runtime_status == "ready",
                )
            ).all()
            inbounds = [
                inbound
                for inbound in inbounds
                if required_operation in inbound.operations
            ]
            if eligibility is not None:
                inbounds = [
                    inbound
                    for inbound in inbounds
                    if self._profile_allowed(user.access_tier, inbound.profile)
                    is eligibility
                ]
            if existing_only:
                assigned_ids = set(
                    self.session.scalars(
                        select(UserAssignment.inbound_instance_id).where(
                            UserAssignment.subscription_id == user.id,
                            UserAssignment.subscription_generation == user.generation,
                        )
                    )
                )
                inbounds = [
                    inbound for inbound in inbounds if inbound.id in assigned_ids
                ]
            if not inbounds:
                continue
            node.desired_revision += 1
            for inbound in inbounds:
                assignment = self.session.scalar(
                    select(UserAssignment).where(
                        UserAssignment.subscription_id == user.id,
                        UserAssignment.subscription_generation == user.generation,
                        UserAssignment.inbound_instance_id == inbound.id,
                    )
                )
                if assignment is None:
                    assignment = UserAssignment(
                        subscription_id=user.id,
                        subscription_generation=user.generation,
                        inbound_instance_id=inbound.id,
                        desired_status=desired_status,
                        actual_status="pending",
                        desired_revision=node.desired_revision,
                    )
                    self.session.add(assignment)
                else:
                    assignment.desired_status = desired_status
                    assignment.desired_revision = node.desired_revision
            command = self._queue_command(
                node,
                user,
                command_type,
                [inbound.instance_id for inbound in inbounds],
                user_payload,
                tombstone_generation=tombstone_generation,
            )
            if command_ids is not None:
                command_ids.append(command.id)

    def _fanout_new_inbound(self, node_id: int, inbound_id: int) -> None:
        node = self._node(node_id)
        if node.role == "subscription_edge":
            return
        users = self.session.scalars(
            select(Subscription).where(
                Subscription.status == "active",
                Subscription.device_blocked_at.is_(None),
            )
        ).all()
        for user in users:
            user = self._user(user.id, for_update=True)
            if user.status != "active" or user.device_blocked_at is not None:
                self.session.commit()
                continue
            inbound = self.session.get(InboundInstance, inbound_id)
            if inbound is None or inbound.runtime_status != "ready":
                self.session.commit()
                continue
            if "user.create" not in inbound.operations:
                self.session.commit()
                continue
            if not self._profile_allowed(user.access_tier, inbound.profile):
                self.session.commit()
                continue
            existing = self.session.scalar(
                select(UserAssignment).where(
                    UserAssignment.subscription_id == user.id,
                    UserAssignment.subscription_generation == user.generation,
                    UserAssignment.inbound_instance_id == inbound.id,
                )
            )
            if existing is not None:
                self.session.commit()
                continue
            node = self.session.scalar(
                select(Node).where(Node.id == node_id).with_for_update()
            )
            if node is None:
                self.session.rollback()
                raise NotFound("node not found")
            node.desired_revision += 1
            assignment = UserAssignment(
                subscription_id=user.id,
                subscription_generation=user.generation,
                inbound_instance_id=inbound.id,
                desired_status="active",
                actual_status="pending",
                desired_revision=node.desired_revision,
            )
            self.session.add(assignment)
            self._queue_command(
                node,
                user,
                "user.upsert",
                [inbound.instance_id],
                {
                    "user_id": user.id,
                    "user_generation": user.generation,
                    "enabled": True,
                    "expires_at": (
                        timestamp(user.expires_at) if user.expires_at else None
                    ),
                    "labels": {},
                },
            )
            self.session.commit()

    def _queue_command(
        self,
        node: Node,
        user: Subscription,
        command_type: str,
        targets: list[str],
        user_payload: dict[str, Any] | None,
        *,
        tombstone_generation: bool = False,
    ) -> Command:
        issued_at = utcnow()
        deadline = issued_at + timedelta(seconds=self.command_deadline_seconds)
        command = Command(
            node_id=node.id,
            subscription_id=user.id,
            subscription_generation=user.generation,
            command_type=command_type,
            desired_revision=node.desired_revision,
            payload={},
            deadline=deadline,
        )
        self.session.add(command)
        self.session.flush()
        command_id = command.id
        payload: dict[str, Any] = {
            "command_id": command_id,
            "command_type": command_type,
            "issued_at": timestamp(issued_at),
            "deadline": timestamp(deadline),
            "desired_revision": node.desired_revision,
            "target_inbound_instance_ids": sorted(targets),
        }
        if command_type == "user.upsert":
            payload["user"] = user_payload
        else:
            payload.update(
                {
                    "user_id": user.id,
                    "user_generation": user.generation,
                }
            )
            if command_type == "user.delete":
                payload["tombstone_generation"] = tombstone_generation
        message = envelope(
            node_id=node.id,
            message_type="command",
            correlation_id=str(command_id),
            payload=payload,
        )
        command.payload = message
        self.session.add(CommandOutbox(command_id=command.id))
        return command

    @staticmethod
    def _access_tier(value: str) -> str:
        if value not in VALID_ACCESS_TIERS:
            raise InvalidTransition("access_tier must be standard or regions")
        return value

    @staticmethod
    def _profile_allowed(access_tier: str, profile: str) -> bool:
        return access_tier == "regions" or profile != "xhttp-cdn"

    @staticmethod
    def _future_expiry(value: datetime) -> datetime:
        if value.tzinfo is None or value.utcoffset() is None:
            raise InvalidTransition("expires_at must include a timezone")
        now = utcnow()
        normalized = value.astimezone(now.tzinfo)
        if normalized <= now:
            raise InvalidTransition("expires_at must be in the future")
        return normalized

    def _finalize_deleted_if_complete(self, user: Subscription) -> None:
        if user.status != "deleting":
            return
        assignments = self.session.scalars(
            select(UserAssignment).where(
                UserAssignment.subscription_id == user.id,
                UserAssignment.subscription_generation == user.generation,
            )
        ).all()
        if assignments and any(item.actual_status != "deleted" for item in assignments):
            return
        user.status = "deleted"
        user.deleted_at = utcnow()
        user.token.status = "revoked"
        user.token.revoked_at = utcnow()
        for config in self.session.scalars(
            select(ClientConfig)
            .join(UserAssignment, ClientConfig.assignment_id == UserAssignment.id)
            .where(UserAssignment.subscription_id == user.id)
        ):
            config.published = False

    def _user(self, user_id: int | str, *, for_update: bool = False) -> Subscription:
        user = self.session.get(
            Subscription,
            int(user_id),
            with_for_update=for_update,
            populate_existing=for_update,
        )
        if user is None:
            raise NotFound("user not found")
        return user

    def _node(self, node_id: int | str) -> Node:
        node = self.session.get(Node, int(node_id))
        if node is None or node.status != "active":
            raise NotFound("active node not found")
        return node

    def _audit(
        self,
        actor: str,
        operation: str,
        target_type: str,
        target_id: str,
        before: dict[str, Any] | None,
        after: dict[str, Any] | None,
    ) -> None:
        self.session.add(
            AuditLog(
                actor=actor,
                operation=operation,
                target_type=target_type,
                target_id=target_id,
                before=before,
                after=after,
            )
        )

    @staticmethod
    def _actual_status(command_type: str, effect: str) -> str:
        if command_type in {"user.upsert", "user.enable"}:
            return "active"
        if command_type == "user.disable":
            return "suspended"
        if command_type == "user.delete":
            return "deleted"
        return effect

    @staticmethod
    def _retry_delay(attempt: int) -> float:
        schedule = (5, 15, 60, 300, 1_800, 3_600)
        cap = schedule[min(attempt, len(schedule) - 1)]
        return random.uniform(0, cap)

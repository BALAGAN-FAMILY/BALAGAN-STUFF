"""Canonical subscription rendering and durable edge reconciliation."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from datetime import timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from .config import Settings
from .messages import envelope, timestamp
from .models import (
    Command,
    CommandOutbox,
    Node,
    NodeReport,
    Subscription,
    SubscriptionToken,
    utcnow,
)
from .services import CoreService
from .subscription_presentation import (
    build_happ_routing_link,
    happ_headers,
    render_happ_contents,
)


@dataclass(frozen=True, slots=True)
class SubscriptionSnapshot:
    content: str
    headers: dict[str, str]
    digest: str


def render_subscription(
    service: CoreService, settings: Settings, user: Subscription
) -> SubscriptionSnapshot:
    entries = service.subscription_entries_for_user(user)
    whitelist_profiles = frozenset(
        value.strip()
        for value in settings.subscription_whitelist_profiles.split(",")
        if value.strip()
    )
    contents = render_happ_contents(
        entries,
        country_flag=settings.subscription_country_flag,
        country_name=settings.subscription_country_name,
        whitelist_profiles=whitelist_profiles,
        node_countries=settings.subscription_node_countries,
    )
    routing_link = None
    if settings.subscription_routing_enabled:
        routing_link = build_happ_routing_link(
            profile_name=settings.subscription_routing_profile_name,
            geoip_url=settings.subscription_geoip_url,
            geosite_url=settings.subscription_geosite_url,
        )
    upload_bytes, download_bytes = service.user_traffic(user.id)
    family = user.kind == "family"
    headers = {
        key.lower(): value
        for key, value in happ_headers(
            status=user.status,
            expires_at=user.expires_at,
            profile_title="VPN" if family else settings.subscription_profile_title,
            update_interval_hours=(
                1 if family else settings.subscription_update_interval_hours
            ),
            support_url=None if family else settings.subscription_support_url,
            web_page_url=None if family else settings.subscription_web_page_url,
            announcement=None if family else settings.subscription_announcement,
            routing_link=routing_link,
            upload_bytes=upload_bytes,
            download_bytes=download_bytes,
        ).items()
    }
    headers["content-type"] = "text/plain; charset=utf-8"
    headers["subscription-always-hwid-enable"] = "1"
    content = "\n".join(contents) + ("\n" if contents else "")
    canonical = json.dumps(
        {"content": content, "headers": headers},
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )
    return SubscriptionSnapshot(
        content=content,
        headers=headers,
        digest="sha256:" + hashlib.sha256(canonical.encode()).hexdigest(),
    )


def reconcile_subscriptions(
    session: Session, service: CoreService, settings: Settings
) -> int:
    """Compare Core truth to last sent command and the edge's reported manifest."""
    if not settings.subscription_replica_node_name:
        return 0
    node = session.scalar(
        select(Node)
        .where(
            Node.name == settings.subscription_replica_node_name,
            Node.status == "active",
        )
        .with_for_update()
    )
    if node is None:
        return 0
    reports = session.scalars(
        select(NodeReport)
        .where(
            NodeReport.node_id == node.id,
            NodeReport.report_type.in_(["heartbeat", "capability_report"]),
        )
        .order_by(NodeReport.observed_at.desc())
    )
    manifest: dict[str, str] | None = None
    report = None
    for candidate_report in reports:
        report = candidate_report
        candidate = report.payload.get("subscription_replica_manifest")
        if isinstance(candidate, dict):
            manifest = candidate
            break
        report = None
    queued = 0
    tokens = session.scalars(
        select(SubscriptionToken).order_by(SubscriptionToken.id)
    ).all()
    for token in tokens:
        user = session.get(Subscription, token.subscription_id)
        if user is None:
            continue
        deleted = (
            token.revoked_at is not None
            or user.status == "deleted"
            or user.device_blocked_at is not None
        )
        snapshot = None if deleted else render_subscription(service, settings, user)
        digest = "deleted" if snapshot is None else snapshot.digest
        last = session.scalar(
            select(Command)
            .where(
                Command.node_id == node.id,
                Command.subscription_id == user.id,
                Command.command_type.in_(
                    ["subscription.upsert", "subscription.delete"]
                ),
            )
            .order_by(Command.id.desc())
            .limit(1)
        )
        last_payload: dict[str, Any] = last.payload.get("payload", {}) if last else {}
        last_digest = last_payload.get("digest")
        if deleted:
            if last is None and (manifest is None or token.token_hash not in manifest):
                continue
            if (
                manifest is not None
                and token.token_hash not in manifest
                and (last is None or last.status in {"succeeded", "failed", "expired"})
            ):
                continue
        if last is not None and last_digest == digest:
            if last.status not in {"failed", "expired"}:
                if manifest is None or manifest.get(token.token_hash) == digest:
                    continue
                # A report older than the command cannot prove that it was lost.
                if report is not None and report.observed_at <= last.created_at:
                    continue
                if last.status not in {"succeeded"}:
                    continue
        node.desired_revision += 1
        issued_at = utcnow()
        deadline = issued_at + timedelta(seconds=settings.command_deadline_seconds)
        command_type = "subscription.delete" if deleted else "subscription.upsert"
        command = Command(
            node_id=node.id,
            subscription_id=user.id,
            subscription_generation=user.generation,
            command_type=command_type,
            desired_revision=node.desired_revision,
            payload={},
            deadline=deadline,
        )
        session.add(command)
        session.flush()
        payload: dict[str, Any] = {
            "command_id": command.id,
            "command_type": command_type,
            "user_id": user.id,
            "user_generation": user.generation,
            "issued_at": timestamp(issued_at),
            "deadline": timestamp(deadline),
            "desired_revision": node.desired_revision,
            "token_hash": token.token_hash,
            "digest": digest,
        }
        if snapshot is not None:
            payload["content"] = snapshot.content
            payload["headers"] = snapshot.headers
        command.payload = envelope(
            node_id=node.id,
            message_type="command",
            correlation_id=str(command.id),
            payload=payload,
        )
        session.add(CommandOutbox(command_id=command.id))
        queued += 1
    session.commit()
    return queued

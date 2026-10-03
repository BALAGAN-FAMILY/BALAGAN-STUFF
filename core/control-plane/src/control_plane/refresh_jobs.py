"""Durable, bounded subscription refresh orchestration."""

from __future__ import annotations

import hashlib
from datetime import UTC, timedelta

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from .config import Settings
from .crypto import ConfigCipher
from .models import (
    Command,
    Node,
    NodeReport,
    RefreshJob,
    Subscription,
    SubscriptionToken,
    User,
    utcnow,
)
from .services import CoreService, InvalidTransition, NotFound
from .subscription_replica import render_subscription


def create_refresh_job(
    session: Session,
    *,
    scope: str,
    actor_telegram_id: int,
    admin_telegram_ids: list[int],
) -> RefreshJob:
    if scope == "admins" and not admin_telegram_ids:
        raise InvalidTransition("administrator list is empty")
    if session.scalar(select(RefreshJob.id).where(RefreshJob.active_slot.is_(True))):
        raise InvalidTransition("a subscription refresh is already running")
    query = select(Subscription.id).where(
        Subscription.status == "active", Subscription.device_blocked_at.is_(None)
    )
    if scope == "admins":
        query = query.join(User, User.id == Subscription.user_id).where(
            Subscription.kind == "regular",
            User.telegram_id.in_(admin_telegram_ids),
        )
    targets = list(session.scalars(query.order_by(Subscription.id)))
    job = RefreshJob(
        scope=scope,
        actor_telegram_id=actor_telegram_id,
        status="queued",
        active_slot=True,
        target_subscription_ids=targets,
        command_ids=[],
        replica_confirmed_ids=[],
        skipped_subscription_ids=[],
        replica_cursor=0,
        next_index=0,
        skipped=0,
        node_succeeded=0,
    )
    session.add(job)
    try:
        session.commit()
    except IntegrityError as exc:
        session.rollback()
        raise InvalidTransition("a subscription refresh is already running") from exc
    return job


def get_refresh_job(session: Session, job_id: int) -> RefreshJob:
    job = session.get(RefreshJob, job_id)
    if job is None:
        raise NotFound("refresh job not found")
    return job


def process_one_refresh_job(
    session: Session,
    *,
    public_url: str,
    config_cipher: ConfigCipher,
    command_deadline_seconds: int,
    replica_settings: Settings | None = None,
) -> bool:
    job = session.scalar(
        select(RefreshJob)
        .where(RefreshJob.active_slot.is_(True))
        .order_by(RefreshJob.id)
        .with_for_update(skip_locked=True)
    )
    if job is None:
        return False
    created_at = job.created_at
    if created_at.tzinfo is None:
        created_at = created_at.replace(tzinfo=UTC)
    if utcnow() - created_at > timedelta(hours=4):
        _finish(job, "failed", "refresh timed out")
        session.commit()
        return True
    if job.status == "waiting_nodes":
        _check_node_results(session, job, replica_settings)
        session.commit()
        return True
    if job.status == "waiting_replica":
        if replica_settings is None:
            _finish(job, "complete")
        else:
            _check_replica(
                session,
                job,
                settings=replica_settings,
                public_url=public_url,
                config_cipher=config_cipher,
                command_deadline_seconds=command_deadline_seconds,
            )
        session.commit()
        return True
    job.status = "running"
    targets = job.target_subscription_ids
    if job.next_index < len(targets):
        subscription_id = targets[job.next_index]
        subscription = session.scalar(
            select(Subscription)
            .where(Subscription.id == subscription_id)
            .with_for_update()
        )
        if (
            subscription is None or subscription.status != "active"
            or subscription.device_blocked_at is not None
        ):
            job.skipped += 1
            job.skipped_subscription_ids = [
                *job.skipped_subscription_ids,
                subscription_id,
            ]
        else:
            service = CoreService(
                session,
                public_url=public_url,
                config_cipher=config_cipher,
                command_deadline_seconds=command_deadline_seconds,
            )
            command_ids: list[int] = []
            service.queue_refresh_user_configs(
                subscription_id, command_ids=command_ids
            )
            if not command_ids:
                _finish(job, "failed", "no ready inbound for an active subscription")
            else:
                job.command_ids = [*job.command_ids, *command_ids]
        job.next_index += 1
    if job.status != "failed" and job.next_index >= len(targets):
        job.status = "waiting_nodes" if job.command_ids else "complete"
        if job.status == "complete":
            _finish(job, "complete")
    session.commit()
    return True


def _check_node_results(
    session: Session, job: RefreshJob, settings: Settings | None
) -> None:
    statuses = list(
        session.scalars(select(Command.status).where(Command.id.in_(job.command_ids)))
    )
    job.node_succeeded = statuses.count("succeeded")
    if len(statuses) != len(job.command_ids):
        _finish(job, "failed", "refresh command is missing")
    elif any(status in {"failed", "expired"} for status in statuses):
        _finish(job, "failed", "one or more node commands failed")
    elif job.node_succeeded == len(job.command_ids):
        if settings and settings.subscription_replica_node_name:
            job.status = "waiting_replica"
        else:
            _finish(job, "complete")


def _check_replica(
    session: Session,
    job: RefreshJob,
    *,
    settings: Settings,
    public_url: str,
    config_cipher: ConfigCipher,
    command_deadline_seconds: int,
) -> None:
    remaining = [
        subscription_id
        for subscription_id in job.target_subscription_ids
        if subscription_id not in job.skipped_subscription_ids
        and subscription_id not in job.replica_confirmed_ids
    ]
    if not remaining:
        _finish(job, "complete")
        return
    node = session.scalar(
        select(Node).where(Node.name == settings.subscription_replica_node_name)
    )
    if node is None or node.status != "active":
        return
    reports = session.scalars(
        select(NodeReport)
        .where(
            NodeReport.node_id == node.id,
            NodeReport.report_type.in_(["heartbeat", "capability_report"]),
        )
        .order_by(NodeReport.observed_at.desc())
    )
    manifest = next(
        (
            report.payload["subscription_replica_manifest"]
            for report in reports
            if isinstance(report.payload.get("subscription_replica_manifest"), dict)
        ),
        None,
    )
    if manifest is None:
        return
    subscription_id = remaining[job.replica_cursor % len(remaining)]
    job.replica_cursor += 1
    subscription = session.get(Subscription, subscription_id)
    token = session.scalar(
        select(SubscriptionToken).where(
            SubscriptionToken.subscription_id == subscription_id
        )
    )
    if (
        subscription is None
        or subscription.status != "active"
        or token is None
        or token.revoked_at is not None
    ):
        _finish(job, "failed", "subscription became unavailable during refresh")
        return
    service = CoreService(
        session,
        public_url=public_url,
        config_cipher=config_cipher,
        command_deadline_seconds=command_deadline_seconds,
    )
    expected = hashlib.sha256(
        render_subscription(service, settings, subscription).content.encode()
    ).hexdigest()
    reported_digest = manifest.get(token.token_hash)
    if not reported_digest:
        return
    commands = session.scalars(
        select(Command)
        .where(
            Command.node_id == node.id,
            Command.subscription_id == subscription_id,
            Command.command_type == "subscription.upsert",
            Command.status == "succeeded",
        )
        .order_by(Command.id.desc())
        .limit(20)
    )
    for command in commands:
        payload = command.payload.get("payload", {})
        content = payload.get("content")
        if (
            payload.get("digest") == reported_digest
            and isinstance(content, str)
            and hashlib.sha256(content.encode()).hexdigest() == expected
        ):
            job.replica_confirmed_ids = [
                *job.replica_confirmed_ids,
                subscription_id,
            ]
            break
    if len(job.replica_confirmed_ids) + len(job.skipped_subscription_ids) == len(
        job.target_subscription_ids
    ):
        _finish(job, "complete")


def _finish(job: RefreshJob, status: str, reason: str | None = None) -> None:
    job.status = status
    job.active_slot = None
    job.completed_at = utcnow()
    job.failure_reason = reason

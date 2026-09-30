"""Durable, bounded subscription refresh orchestration."""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from .crypto import ConfigCipher
from .models import RefreshJob, Subscription, User, utcnow
from .services import CoreService, InvalidTransition, NotFound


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
    query = select(Subscription.id).where(Subscription.status == "active")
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
        next_index=0,
        skipped=0,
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
) -> bool:
    job = session.scalar(
        select(RefreshJob)
        .where(RefreshJob.active_slot.is_(True))
        .order_by(RefreshJob.id)
        .with_for_update(skip_locked=True)
    )
    if job is None:
        return False
    job.status = "running"
    targets = job.target_subscription_ids
    if job.next_index < len(targets):
        subscription_id = targets[job.next_index]
        subscription = session.scalar(
            select(Subscription)
            .where(Subscription.id == subscription_id)
            .with_for_update()
        )
        if subscription is None or subscription.status != "active":
            job.skipped += 1
        else:
            service = CoreService(
                session,
                public_url=public_url,
                config_cipher=config_cipher,
                command_deadline_seconds=command_deadline_seconds,
            )
            service.queue_refresh_user_configs(subscription_id)
        job.next_index += 1
    if job.next_index >= len(targets):
        job.status = "completed"
        job.active_slot = None
        job.completed_at = utcnow()
    session.commit()
    return True

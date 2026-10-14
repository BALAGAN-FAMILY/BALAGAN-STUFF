from __future__ import annotations

import asyncio
import json
import logging
import secrets
from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager
from html import escape

import httpx
from fastapi import Depends, FastAPI, Header, HTTPException
from fastapi.responses import HTMLResponse
from sqlalchemy import select
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from .config import Settings, get_settings
from .core_client import CoreClient
from .database import Base, create_database_engine, create_session_factory
from .models import (
    Customer,
    DiscountPromo,
    Order,
    Partner,
    Subscription,
    now_utc,
)
from .plans import seed_plans
from .provider import PaymentProvider, TestProvider, YooKassaProvider
from .reissues import (
    enriched_overages,
    process_one_reissue,
    reissue_status,
    schedule_device_overage_alerts,
    start_reissue,
)
from .schemas import (
    AckRequest,
    AdminGrantRequest,
    AdminRefreshRequest,
    AdminReissueRequest,
    AdminRenewRequest,
    AdminSuspendRequest,
    CustomerRequest,
    DiscountPromoCreateRequest,
    DiscountPromoUpdateRequest,
    OrderRequest,
    PartnerRequest,
    PartnerToggleRequest,
    PromoRequest,
    RenewalOrderRequest,
    TestPaymentRequest,
)
from .service import (
    BillingError,
    BillingService,
    PaymentProviderUnavailable,
    expire_subscriptions,
    process_one_job,
    process_one_pending_payment,
    schedule_expiry_reminders,
)

logger = logging.getLogger("billing.worker")


async def _run_worker(
    stop: asyncio.Event,
    sessions,
    provider: PaymentProvider,
    core: CoreClient,
    *,
    payment_poll_seconds: float,
    worker_interval_seconds: float,
) -> None:
    consecutive_failures = 0
    next_reminder_scan = 0.0
    next_overage_scan = 0.0
    while not stop.is_set():
        iteration_failed = False
        try:
            await asyncio.to_thread(
                process_one_pending_payment,
                sessions,
                provider,
                poll_seconds=payment_poll_seconds,
            )
        except Exception:
            iteration_failed = True
            logger.exception("payment reconciliation iteration failed")
        try:
            await asyncio.to_thread(process_one_job, sessions, core)
        except Exception:
            iteration_failed = True
            logger.exception("provisioning iteration failed")
        try:
            await asyncio.to_thread(process_one_reissue, sessions, core)
        except Exception:
            iteration_failed = True
            logger.exception("subscription reissue iteration failed")
        clock = asyncio.get_running_loop().time()
        if clock >= next_reminder_scan:
            next_reminder_scan = clock + 60
            try:
                await asyncio.to_thread(expire_subscriptions, sessions)
                await asyncio.to_thread(schedule_expiry_reminders, sessions)
            except Exception:
                iteration_failed = True
                logger.exception("expiry reminder scheduling iteration failed")
        if clock >= next_overage_scan:
            next_overage_scan = clock + 5
            try:
                await asyncio.to_thread(schedule_device_overage_alerts, sessions, core)
            except Exception:
                iteration_failed = True
                logger.exception("device overage scheduling iteration failed")

        if iteration_failed:
            consecutive_failures += 1
        else:
            consecutive_failures = 0
        delay = min(
            30.0,
            worker_interval_seconds * (2 ** min(consecutive_failures, 5)),
        )
        try:
            await asyncio.wait_for(stop.wait(), timeout=delay)
        except TimeoutError:
            pass


def create_app(
    settings: Settings | None = None,
    *,
    engine: Engine | None = None,
    create_schema: bool = False,
    core_client: CoreClient | None = None,
    payment_provider: PaymentProvider | None = None,
) -> FastAPI:
    config = settings or get_settings()
    database_engine = engine or create_database_engine(config.database_url)
    if create_schema:
        Base.metadata.create_all(database_engine)
    sessions = create_session_factory(database_engine)
    with sessions() as session:
        seed_plans(session)
    provider = payment_provider or _build_provider(config)
    core = core_client or CoreClient(
        config.core_url, config.core_admin_key.get_secret_value()
    )

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        stop = asyncio.Event()

        task = asyncio.create_task(
            _run_worker(
                stop,
                sessions,
                provider,
                core,
                payment_poll_seconds=config.payment_poll_seconds,
                worker_interval_seconds=config.worker_interval_seconds,
            )
        )
        yield
        stop.set()
        await task
        core.close()
        provider.close()

    app = FastAPI(title="BALAGAN Billing", version="0.1.0", lifespan=lifespan)

    def session() -> Iterator[Session]:
        with sessions() as value:
            yield value

    def auth(key: str | None = Header(default=None, alias="X-Service-Key")) -> None:
        if key is None or not secrets.compare_digest(
            key, config.service_api_key.get_secret_value()
        ):
            raise HTTPException(status_code=403, detail="invalid service key")

    def require_admin_actor(
        actor_telegram_id: int | None = Header(
            default=None, alias="X-Actor-Telegram-Id"
        ),
        db: Session = Depends(session),
    ) -> int:
        if actor_telegram_id is None:
            raise HTTPException(status_code=403, detail="administrator required")
        actor = db.scalar(
            select(Customer).where(Customer.telegram_id == actor_telegram_id)
        )
        if actor is None or not actor.is_admin:
            raise HTTPException(status_code=403, detail="administrator required")
        return actor_telegram_id

    @app.get("/health")
    def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.post("/api/v1/customers", dependencies=[Depends(auth)])
    def customer(request: CustomerRequest, db: Session = Depends(session)) -> dict:
        item = BillingService(db, provider).upsert_customer(
            request.telegram_id, request.username, request.full_name, request.ref_code
        )
        return {"customer_id": item.id, "telegram_id": item.telegram_id}

    @app.post("/api/v1/promos", dependencies=[Depends(auth)])
    def apply_promo(request: PromoRequest, db: Session = Depends(session)) -> dict:
        try:
            return BillingService(db, provider).apply_promo_code(
                request.telegram_id, request.promo_code
            )
        except BillingError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

    @app.get("/api/v1/partners/{telegram_id}", dependencies=[Depends(auth)])
    def partner_stats(telegram_id: int, db: Session = Depends(session)) -> dict:
        service = BillingService(db, provider)
        partner = service.partner_for_telegram(telegram_id)
        if partner is None:
            raise HTTPException(status_code=404, detail="partner not found")
        return service.partner_stats(partner)

    @app.get("/api/v1/plans", dependencies=[Depends(auth)])
    def plans(
        telegram_id: int | None = None, db: Session = Depends(session)
    ) -> list[dict]:
        return BillingService(db, provider).list_plan_prices(telegram_id)

    @app.post("/api/v1/orders", dependencies=[Depends(auth)])
    def create_order(request: OrderRequest, db: Session = Depends(session)) -> dict:
        if config.provider == "test" and request.telegram_id not in set(
            config.test_payer_ids
        ):
            raise HTTPException(status_code=403, detail="test payments are restricted")
        try:
            order, checkout = BillingService(db, provider).create_order(
                request.telegram_id, request.plan_code, request.idempotency_key
            )
        except PaymentProviderUnavailable as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc
        except BillingError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        return _order(order, checkout, db)

    @app.post("/api/v1/orders/renewal", dependencies=[Depends(auth)])
    def create_renewal_order(
        request: RenewalOrderRequest, db: Session = Depends(session)
    ) -> dict:
        if config.provider == "test" and request.telegram_id not in set(
            config.test_payer_ids
        ):
            raise HTTPException(status_code=403, detail="test payments are restricted")
        try:
            order, checkout = BillingService(
                db, provider
            ).create_customer_renewal_order(
                request.telegram_id,
                request.subscription_id,
                request.plan_code,
                request.idempotency_key,
            )
        except PaymentProviderUnavailable as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc
        except BillingError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        return _order(order, checkout, db)

    @app.get("/api/v1/customers/{telegram_id}", dependencies=[Depends(auth)])
    def get_customer(telegram_id: int, db: Session = Depends(session)) -> dict:
        item = db.scalar(select(Customer).where(Customer.telegram_id == telegram_id))
        if item is None:
            raise HTTPException(status_code=404, detail="customer not found")
        _attach_subscriptions(db, item)
        return _customer(item)

    @app.get(
        "/api/v1/customers/{telegram_id}/subscriptions",
        dependencies=[Depends(auth)],
    )
    def customer_subscriptions(
        telegram_id: int, db: Session = Depends(session)
    ) -> list[dict]:
        items = list(
            db.scalars(
                select(Subscription)
                .where(
                    Subscription.telegram_id == telegram_id,
                    Subscription.status != "replaced",
                )
                .order_by(Subscription.created_at.desc())
            )
        )
        core_ids = sorted(
            {item.core_subscription_id for item in items if item.core_subscription_id}
        )
        usage: dict[int, dict] = {}
        try:
            for index in range(0, len(core_ids), 100):
                usage.update(core.device_usage(core_ids[index : index + 100]))
        except (httpx.HTTPError, ValueError, KeyError):
            logger.warning("Core device usage temporarily unavailable", exc_info=True)
        result = []
        for item in items:
            current = usage.get(item.core_subscription_id)
            if current is not None and current.get("device_limit") != item.device_limit:
                logger.error(
                    "Core/Billing device limit mismatch for subscription %s", item.id
                )
                current = None
            result.append(_subscription(item, current))
        return result

    @app.post(
        "/api/v1/customers/{telegram_id}/subscriptions/{subscription_id}/devices/reset",
        dependencies=[Depends(auth)],
    )
    def reset_customer_subscription_devices(
        telegram_id: int, subscription_id: int, db: Session = Depends(session)
    ) -> dict:
        item = db.scalar(
            select(Subscription)
            .where(
                Subscription.id == subscription_id,
                Subscription.telegram_id == telegram_id,
            )
            .with_for_update()
        )
        if item is None:
            raise HTTPException(status_code=404, detail="subscription not found")
        if (
            item.status != "active"
            or _subscription_expired(item)
            or item.core_subscription_id is None
        ):
            raise HTTPException(status_code=409, detail="active subscription required")
        try:
            result = core.reset_subscription_devices(item.core_subscription_id)
        except httpx.HTTPError as exc:
            raise HTTPException(
                status_code=503, detail="Core reset unavailable"
            ) from exc
        if (
            result.get("subscription_id") != item.core_subscription_id
            or result.get("device_limit") != item.device_limit
            or result.get("device_count") != 0
        ):
            raise HTTPException(status_code=503, detail="Core reset mismatch")
        return {
            "subscription_id": item.id,
            "device_count": 0,
            "device_limit": item.device_limit,
        }

    @app.get(
        "/api/v1/customers/{telegram_id}/subscriptions/{subscription_id}/renewal-plans",
        dependencies=[Depends(auth)],
    )
    def renewal_plans(
        telegram_id: int, subscription_id: int, db: Session = Depends(session)
    ) -> list[dict]:
        try:
            return BillingService(db, provider).list_renewal_plans(
                telegram_id, subscription_id
            )
        except BillingError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @app.get("/api/v1/orders/{order_id}", dependencies=[Depends(auth)])
    def get_order(order_id: int, db: Session = Depends(session)) -> dict:
        try:
            order, checkout = BillingService(db, provider).reconcile_order(order_id)
        except PaymentProviderUnavailable as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc
        except BillingError as exc:
            status = 404 if str(exc) == "order not found" else 409
            raise HTTPException(status_code=status, detail=str(exc)) from exc
        return _order(order, checkout, db)

    @app.post("/webhooks/yookassa")
    def yookassa_webhook(payload: dict, db: Session = Depends(session)) -> dict:
        if provider.name != "yookassa":
            raise HTTPException(status_code=404, detail="webhook is disabled")
        if payload.get("type") != "notification":
            return {"status": "ignored"}
        event = payload.get("event")
        if event not in {"payment.succeeded", "payment.canceled", "refund.succeeded"}:
            return {"status": "ignored"}
        payment = payload.get("object")
        payment_id = payment.get("id") if isinstance(payment, dict) else None
        if not isinstance(payment_id, str) or not payment_id:
            return {"status": "ignored"}
        try:
            service = BillingService(db, provider)
            order = (
                service.reconcile_refund(payment_id)
                if event == "refund.succeeded"
                else service.reconcile_provider_payment(payment_id)
            )
        except PaymentProviderUnavailable as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc
        except BillingError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        return {"status": "ok" if order is not None else "ignored"}

    @app.post(
        "/internal/v1/admin/partners",
        dependencies=[Depends(auth), Depends(require_admin_actor)],
    )
    def admin_create_partner(
        request: PartnerRequest, db: Session = Depends(session)
    ) -> dict:
        try:
            partner = BillingService(db, provider).create_partner(
                **request.model_dump()
            )
        except BillingError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        return _partner(BillingService(db, provider), partner)

    @app.get(
        "/internal/v1/admin/partners",
        dependencies=[Depends(auth), Depends(require_admin_actor)],
    )
    def admin_partners(db: Session = Depends(session)) -> list[dict]:
        service = BillingService(db, provider)
        return [_partner(service, item) for item in service.list_partners()]

    @app.get(
        "/internal/v1/admin/partners/{ref_code}",
        dependencies=[Depends(auth), Depends(require_admin_actor)],
    )
    def admin_partner(ref_code: str, db: Session = Depends(session)) -> dict:
        service = BillingService(db, provider)
        try:
            return _partner(service, service._partner_by_ref(ref_code))
        except BillingError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @app.post(
        "/internal/v1/admin/partners/{ref_code}/active",
        dependencies=[Depends(auth), Depends(require_admin_actor)],
    )
    def admin_partner_active(
        ref_code: str,
        request: PartnerToggleRequest,
        db: Session = Depends(session),
    ) -> dict:
        service = BillingService(db, provider)
        try:
            return _partner(
                service, service.set_partner_active(ref_code, request.is_active)
            )
        except BillingError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @app.delete(
        "/internal/v1/admin/partners/{ref_code}",
        dependencies=[Depends(auth), Depends(require_admin_actor)],
    )
    def admin_delete_partner(ref_code: str, db: Session = Depends(session)) -> dict:
        try:
            deleted_ref_code = BillingService(db, provider).delete_partner(ref_code)
        except BillingError as exc:
            status = 404 if str(exc) == "partner not found" else 409
            raise HTTPException(status_code=status, detail=str(exc)) from exc
        return {"status": "deleted", "ref_code": deleted_ref_code}

    @app.post(
        "/internal/v1/admin/discount-promos",
        dependencies=[Depends(auth)],
    )
    def admin_create_discount_promo(
        request: DiscountPromoCreateRequest,
        actor_telegram_id: int = Depends(require_admin_actor),
        db: Session = Depends(session),
    ) -> dict:
        try:
            promo = BillingService(db, provider).create_discount_promo(
                actor_telegram_id=actor_telegram_id,
                **request.model_dump(),
            )
        except BillingError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        return _discount_promo(promo)

    @app.get(
        "/internal/v1/admin/discount-promos",
        dependencies=[Depends(auth), Depends(require_admin_actor)],
    )
    def admin_discount_promos(db: Session = Depends(session)) -> list[dict]:
        return [
            _discount_promo(item)
            for item in BillingService(db, provider).list_discount_promos()
        ]

    @app.get(
        "/internal/v1/admin/discount-promos/{promo_id}",
        dependencies=[Depends(auth), Depends(require_admin_actor)],
    )
    def admin_discount_promo(promo_id: int, db: Session = Depends(session)) -> dict:
        try:
            return _discount_promo(
                BillingService(db, provider).discount_promo(promo_id)
            )
        except BillingError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @app.patch(
        "/internal/v1/admin/discount-promos/{promo_id}",
        dependencies=[Depends(auth), Depends(require_admin_actor)],
    )
    def admin_update_discount_promo(
        promo_id: int,
        request: DiscountPromoUpdateRequest,
        db: Session = Depends(session),
    ) -> dict:
        values = request.model_dump(exclude_none=True)
        if not values:
            raise HTTPException(
                status_code=422,
                detail="at least one field is required",
            )
        try:
            promo = BillingService(db, provider).update_discount_promo(
                promo_id, **values
            )
        except BillingError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        return _discount_promo(promo)

    @app.get("/internal/v1/notifications", dependencies=[Depends(auth)])
    def notifications(db: Session = Depends(session)) -> list[dict]:
        return [
            {
                "notification_id": item.id,
                "telegram_id": item.telegram_id,
                "kind": item.kind,
                "payload": json.loads(item.payload),
            }
            for item in BillingService(db, provider).list_notifications()
        ]

    @app.post("/internal/v1/notifications/ack", dependencies=[Depends(auth)])
    def acknowledge(request: AckRequest, db: Session = Depends(session)) -> dict:
        BillingService(db, provider).acknowledge_notification(request.notification_id)
        return {"status": "ok"}

    @app.post(
        "/internal/v1/admin/grants",
        dependencies=[Depends(auth)],
    )
    def admin_grant(
        request: AdminGrantRequest,
        db: Session = Depends(session),
        actor_telegram_id: int = Depends(require_admin_actor),
    ) -> dict:
        if request.actor_telegram_id != actor_telegram_id:
            raise HTTPException(status_code=403, detail="administrator mismatch")
        service = BillingService(db, provider)
        service.upsert_customer(request.telegram_id, None, None, mark_started=False)
        order = service.create_admin_grant_order(
            request.telegram_id, request.plan_code, request.idempotency_key
        )
        return _order(order, db=db)

    @app.post(
        "/internal/v1/admin/renewals",
        dependencies=[Depends(auth)],
    )
    def admin_renew(
        request: AdminRenewRequest,
        db: Session = Depends(session),
        actor_telegram_id: int = Depends(require_admin_actor),
    ) -> dict:
        if request.actor_telegram_id != actor_telegram_id:
            raise HTTPException(status_code=403, detail="administrator mismatch")
        try:
            order = BillingService(db, provider).create_admin_renewal_order(
                request.telegram_id,
                request.subscription_id,
                request.plan_code,
                request.idempotency_key,
            )
        except BillingError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        return _order(order, db=db)

    @app.get(
        "/internal/v1/admin/stats",
        dependencies=[Depends(auth), Depends(require_admin_actor)],
    )
    def admin_stats(db: Session = Depends(session)) -> dict:
        return BillingService(db, provider).admin_stats()

    @app.post(
        "/internal/v1/admin/refresh-jobs",
        dependencies=[Depends(auth)],
        status_code=202,
    )
    def admin_refresh_job(
        request: AdminRefreshRequest,
        db: Session = Depends(session),
        actor_telegram_id: int = Depends(require_admin_actor),
    ) -> dict:
        admin_ids = list(
            db.scalars(select(Customer.telegram_id).where(Customer.is_admin.is_(True)))
        )
        try:
            return core.create_refresh_job(
                scope=request.scope,
                actor_telegram_id=actor_telegram_id,
                admin_telegram_ids=admin_ids if request.scope == "admins" else [],
            )
        except httpx.HTTPStatusError as exc:
            if exc.response.status_code == 409:
                raise HTTPException(
                    status_code=409, detail="refresh job already running"
                ) from exc
            raise HTTPException(status_code=502, detail="Core unavailable") from exc
        except httpx.RequestError as exc:
            raise HTTPException(status_code=502, detail="Core unavailable") from exc

    @app.get(
        "/internal/v1/admin/refresh-jobs/{job_id}",
        dependencies=[Depends(auth)],
    )
    def admin_refresh_job_status(
        job_id: int,
        actor_telegram_id: int = Depends(require_admin_actor),
    ) -> dict:
        _ = actor_telegram_id
        try:
            return core.refresh_job_status(job_id)
        except (httpx.HTTPStatusError, httpx.RequestError) as exc:
            raise HTTPException(status_code=502, detail="Core unavailable") from exc

    @app.get(
        "/internal/v1/admin/device-overages",
        dependencies=[Depends(auth), Depends(require_admin_actor)],
    )
    def admin_device_overages(db: Session = Depends(session)) -> list[dict]:
        try:
            return enriched_overages(db, core)
        except (httpx.HTTPError, ValueError, KeyError) as exc:
            raise HTTPException(status_code=502, detail="Core unavailable") from exc

    @app.post(
        "/internal/v1/admin/subscriptions/{subscription_id}/reissue",
        dependencies=[Depends(auth)],
        status_code=202,
    )
    def admin_start_reissue(
        subscription_id: int,
        request: AdminReissueRequest,
        db: Session = Depends(session),
        actor_telegram_id: int = Depends(require_admin_actor),
    ) -> dict:
        try:
            start_reissue(
                db,
                subscription_id=subscription_id,
                telegram_id=request.telegram_id,
                actor_telegram_id=actor_telegram_id,
            )
            return reissue_status(db, subscription_id)
        except BillingError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

    @app.get(
        "/internal/v1/admin/subscriptions/{subscription_id}/reissue",
        dependencies=[Depends(auth), Depends(require_admin_actor)],
    )
    def admin_reissue_status(
        subscription_id: int, db: Session = Depends(session)
    ) -> dict:
        try:
            return reissue_status(db, subscription_id)
        except BillingError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @app.get(
        "/internal/v1/admin/customers",
        dependencies=[Depends(auth), Depends(require_admin_actor)],
    )
    def admin_customer_search(query: str, db: Session = Depends(session)) -> dict:
        item = BillingService(db, provider).find_customer(query)
        if item is None:
            raise HTTPException(status_code=404, detail="customer not found")
        _attach_subscriptions(db, item)
        return _customer(item, include_private=True)

    @app.post(
        "/internal/v1/admin/customers/{telegram_id}/suspend",
        dependencies=[Depends(auth)],
    )
    def admin_suspend(
        telegram_id: int,
        request: AdminSuspendRequest,
        db: Session = Depends(session),
        actor_telegram_id: int = Depends(require_admin_actor),
    ) -> dict:
        if request.actor_telegram_id != actor_telegram_id:
            raise HTTPException(status_code=403, detail="administrator mismatch")
        service = BillingService(db, provider)
        item = service.find_customer(str(telegram_id))
        if item is None:
            raise HTTPException(status_code=404, detail="customer not found")
        try:
            service.suspend_customer(
                item, core, actor_telegram_id=request.actor_telegram_id
            )
        except BillingError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except Exception as exc:
            raise HTTPException(status_code=502, detail="Core unavailable") from exc
        _attach_subscriptions(db, item)
        return _customer(item, include_private=False)

    @app.post(
        "/internal/v1/test-payments/{order_id}/confirm",
        dependencies=[Depends(auth)],
    )
    def confirm_internal_test_payment(
        order_id: int,
        request: TestPaymentRequest,
        db: Session = Depends(session),
    ) -> dict:
        test_provider = _test_provider(provider)
        order = _authorized_test_order(config, db, order_id, request.telegram_id)
        confirmed = BillingService(db, provider).confirm_test_payment(
            order.id, test_provider.token(order.id)
        )
        return _order(confirmed, db=db)

    @app.get("/test-pay/{order_id}", response_class=HTMLResponse)
    def test_checkout(order_id: int, token: str) -> str:
        test_provider = _test_provider(provider)
        if not test_provider.verify(order_id, token):
            raise HTTPException(status_code=403, detail="invalid payment signature")
        confirm_url = (
            f"{config.public_url.rstrip('/')}/test-pay/{order_id}/confirm?token={token}"
        )
        return (
            "<html><body><h1>BALAGAN test payment</h1>"
            f'<form method="post" action="{escape(confirm_url, quote=True)}">'
            '<button type="submit">Имитировать успешную оплату</button>'
            "</form></body></html>"
        )

    @app.post("/test-pay/{order_id}/confirm", response_class=HTMLResponse)
    def confirm(order_id: int, token: str, db: Session = Depends(session)) -> str:
        _test_provider(provider)
        _authorized_test_order(config, db, order_id)
        try:
            BillingService(db, provider).confirm_test_payment(order_id, token)
        except BillingError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        return (
            "<html><body><h1>Оплата подтверждена</h1>"
            "<p>Доступ создаётся.</p></body></html>"
        )

    return app


def _build_provider(config: Settings) -> PaymentProvider:
    if config.provider == "test":
        signing_key = config.test_signing_key
        if signing_key is None:
            raise RuntimeError("test signing key is missing")
        return TestProvider(config.public_url, signing_key.get_secret_value())
    if config.provider == "yookassa":
        secret_key = config.yookassa_secret_key
        shop_id = config.yookassa_shop_id
        if secret_key is None or shop_id is None:
            raise RuntimeError("YooKassa credentials are missing")
        return YooKassaProvider(
            shop_id=shop_id,
            secret_key=secret_key.get_secret_value(),
            return_url=config.yookassa_return_url,
            api_url=config.yookassa_api_url,
        )
    raise RuntimeError("payment provider is not implemented")


def _test_provider(provider: PaymentProvider) -> TestProvider:
    if not isinstance(provider, TestProvider):
        raise HTTPException(status_code=404, detail="test payments are disabled")
    return provider


def _authorized_test_order(
    config: Settings,
    db: Session,
    order_id: int,
    telegram_id: int | None = None,
) -> Order:
    order = db.get(Order, order_id)
    if order is None:
        raise HTTPException(status_code=404, detail="order not found")
    customer = db.get(Customer, order.customer_id)
    if customer is None:
        raise HTTPException(status_code=404, detail="customer not found")
    if customer.telegram_id not in set(config.test_payer_ids):
        raise HTTPException(status_code=403, detail="test payments are restricted")
    if telegram_id is not None and telegram_id != customer.telegram_id:
        raise HTTPException(status_code=403, detail="test payer mismatch")
    return order


def _order(
    order: Order, checkout_url: str | None = None, db: Session | None = None
) -> dict:
    promo = (
        db.get(DiscountPromo, order.discount_promo_id)
        if db is not None and order.discount_promo_id is not None
        else None
    )
    return {
        "order_id": order.id,
        "subscription_id": order.subscription_id,
        "status": order.status,
        "operation": order.operation,
        "plan_code": order.plan_code,
        "access_tier": order.access_tier,
        "device_limit": order.device_limit,
        "amount_rubles": order.amount_rubles,
        "base_amount_rubles": order.base_amount_rubles,
        "discount_amount_rubles": order.discount_amount_rubles,
        "discount_promo_code": promo.code if promo else None,
        "currency": order.currency,
        "checkout_url": checkout_url,
        "target_expires_at": order.target_expires_at,
    }


def _discount_promo(promo: DiscountPromo) -> dict:
    return {
        "promo_id": promo.id,
        "code": promo.code,
        "discount_percent": promo.discount_percent,
        "duration_hours": promo.duration_hours,
        "valid_until": promo.valid_until,
        "max_redemptions": promo.max_redemptions,
        "redemption_count": promo.redemption_count,
        "is_active": promo.is_active,
        "created_by_telegram_id": promo.created_by_telegram_id,
        "created_at": promo.created_at,
        "updated_at": promo.updated_at,
    }


def _partner(service: BillingService, partner: Partner) -> dict:
    return service.partner_stats(partner)


def _customer(customer: Customer, *, include_private: bool = True) -> dict:
    subscriptions = list(customer.__dict__.get("_subscriptions", ()))
    active = [
        item
        for item in subscriptions
        if item.status == "active"
        and item.expires_at
        and not _subscription_expired(item)
    ]
    latest_active = max(active, key=lambda item: item.expires_at) if active else None
    suspended = [
        item
        for item in subscriptions
        if item.status == "suspended" and not _subscription_expired(item)
    ]
    latest_suspended = (
        max(suspended, key=lambda item: item.expires_at or item.created_at)
        if suspended
        else None
    )
    expired = [item for item in subscriptions if _subscription_expired(item)]
    latest_expired = (
        max(expired, key=lambda item: item.expires_at or item.created_at)
        if expired
        else None
    )
    current = latest_active or latest_suspended or latest_expired
    current_group = (
        active if latest_active else (suspended if latest_suspended else expired)
    )
    entitlement_status = (
        "active"
        if latest_active
        else (
            "suspended"
            if latest_suspended
            else ("expired" if latest_expired else "none")
        )
    )
    data = {
        "customer_id": customer.id,
        "telegram_id": customer.telegram_id,
        "username": customer.username,
        "full_name": customer.full_name,
        "is_admin": customer.is_admin,
        "entitlement_status": entitlement_status,
        "entitlement_expires_at": current.expires_at if current else None,
        "access_tier": (
            "regions"
            if any(item.plan_code.startswith("reg_") for item in current_group)
            else ("standard" if current_group else None)
        ),
        "has_subscription": bool(current and current.subscription_url),
        "subscription_count": len(subscriptions),
    }
    if include_private:
        data["subscription_url"] = current.subscription_url if current else None
        data["subscriptions"] = [_subscription(item) for item in subscriptions]
    return data


def _attach_subscriptions(db: Session, customer: Customer) -> None:
    customer.__dict__["_subscriptions"] = list(
        db.scalars(
            select(Subscription).where(
                Subscription.telegram_id == customer.telegram_id,
                Subscription.status != "replaced",
            )
        )
    )


def _subscription(item: Subscription, usage: dict | None = None) -> dict:
    return {
        "subscription_id": item.id,
        "telegram_id": item.telegram_id,
        "status": "expired" if _subscription_expired(item) else item.status,
        "plan_code": item.plan_code,
        "device_limit": item.device_limit,
        "device_count": usage.get("device_count") if usage else None,
        "device_blocked": usage.get("device_blocked") if usage else None,
        "device_limit_exceeded": usage.get("device_limit_exceeded") if usage else None,
        "legacy_pricing": item.legacy_pricing,
        "subscription_url": item.subscription_url,
        "issued_at": item.issued_at,
        "created_at": item.created_at,
        "updated_at": item.updated_at,
        "expires_at": item.expires_at,
        "issued_by": item.issued_by,
    }


def _subscription_expired(item: Subscription) -> bool:
    if item.status == "expired":
        return True
    if item.status not in {"active", "suspended"}:
        return False
    if item.expires_at is None:
        return False
    expiry = item.expires_at
    moment = now_utc()
    if expiry.tzinfo is None:
        moment = moment.replace(tzinfo=None)
    return expiry <= moment

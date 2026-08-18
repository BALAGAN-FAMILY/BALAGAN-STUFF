from __future__ import annotations

import asyncio
import json
import secrets
from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager
from html import escape

from fastapi import Depends, FastAPI, Header, HTTPException
from fastapi.responses import HTMLResponse
from sqlalchemy import select
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from .config import Settings, get_settings
from .core_client import CoreClient
from .database import Base, create_database_engine, create_session_factory
from .models import Customer, Order, Plan
from .plans import seed_plans
from .provider import TestProvider
from .schemas import (
    AckRequest,
    AdminGrantRequest,
    AdminSuspendRequest,
    CustomerRequest,
    OrderRequest,
    TestPaymentRequest,
)
from .service import BillingError, BillingService, process_one_job


def create_app(
    settings: Settings | None = None,
    *,
    engine: Engine | None = None,
    create_schema: bool = False,
    core_client: CoreClient | None = None,
) -> FastAPI:
    config = settings or get_settings()
    database_engine = engine or create_database_engine(config.database_url)
    if create_schema:
        Base.metadata.create_all(database_engine)
    sessions = create_session_factory(database_engine)
    with sessions() as session:
        seed_plans(session)
    provider = TestProvider(
        config.public_url, config.test_signing_key.get_secret_value()  # type: ignore[union-attr]
    )
    core = core_client or CoreClient(
        config.core_url, config.core_admin_key.get_secret_value()
    )

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        stop = asyncio.Event()

        async def worker() -> None:
            while not stop.is_set():
                await asyncio.to_thread(process_one_job, sessions, core)
                try:
                    await asyncio.wait_for(
                        stop.wait(), timeout=config.worker_interval_seconds
                    )
                except TimeoutError:
                    pass

        task = asyncio.create_task(worker())
        yield
        stop.set()
        await task
        core.close()

    app = FastAPI(title="BALAGAN Billing", version="0.1.0", lifespan=lifespan)

    def session() -> Iterator[Session]:
        with sessions() as value:
            yield value

    def auth(key: str | None = Header(default=None, alias="X-Service-Key")) -> None:
        if key is None or not secrets.compare_digest(
            key, config.service_api_key.get_secret_value()
        ):
            raise HTTPException(status_code=403, detail="invalid service key")

    @app.get("/health")
    def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.post("/api/v1/customers", dependencies=[Depends(auth)])
    def customer(request: CustomerRequest, db: Session = Depends(session)) -> dict:
        item = BillingService(db, provider).upsert_customer(
            request.telegram_id, request.username, request.full_name
        )
        return {"customer_id": item.id, "telegram_id": item.telegram_id}

    @app.get("/api/v1/plans", dependencies=[Depends(auth)])
    def plans(db: Session = Depends(session)) -> list[dict]:
        return [
            {
                "code": item.code,
                "display_name": item.display_name,
                "duration_days": item.duration_days,
                "price_kopecks": item.price_kopecks,
            }
            for item in db.scalars(
                select(Plan).where(Plan.active.is_(True)).order_by(Plan.sort_order)
            )
        ]

    @app.post("/api/v1/orders", dependencies=[Depends(auth)])
    def create_order(request: OrderRequest, db: Session = Depends(session)) -> dict:
        if config.provider == "test" and request.telegram_id not in set(
            config.test_payer_ids
        ):
            raise HTTPException(
                status_code=403, detail="test payments are restricted"
            )
        try:
            order, checkout = BillingService(db, provider).create_order(
                request.telegram_id, request.plan_code, request.idempotency_key
            )
        except BillingError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        return _order(order, checkout)

    @app.get("/api/v1/customers/{telegram_id}", dependencies=[Depends(auth)])
    def get_customer(telegram_id: int, db: Session = Depends(session)) -> dict:
        item = db.scalar(select(Customer).where(Customer.telegram_id == telegram_id))
        if item is None:
            raise HTTPException(status_code=404, detail="customer not found")
        return _customer(item)

    @app.get("/api/v1/orders/{order_id}", dependencies=[Depends(auth)])
    def get_order(order_id: str, db: Session = Depends(session)) -> dict:
        order = db.get(Order, order_id)
        if order is None:
            raise HTTPException(status_code=404, detail="order not found")
        return _order(order)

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

    @app.post("/internal/v1/admin/grants", dependencies=[Depends(auth)])
    def admin_grant(request: AdminGrantRequest, db: Session = Depends(session)) -> dict:
        service = BillingService(db, provider)
        service.upsert_customer(request.telegram_id, None, None)
        order, _ = service.create_order(
            request.telegram_id, request.plan_code, request.idempotency_key
        )
        service.confirm_test_payment(order.id, provider.token(order.id))
        service.record_admin_action(
            actor_telegram_id=request.actor_telegram_id,
            target_telegram_id=request.telegram_id,
            action="entitlement.grant",
            reference_id=order.id,
            details=request.plan_code,
            once=True,
        )
        return _order(order)

    @app.get("/internal/v1/admin/stats", dependencies=[Depends(auth)])
    def admin_stats(db: Session = Depends(session)) -> dict:
        return BillingService(db, provider).admin_stats()

    @app.get("/internal/v1/admin/actions", dependencies=[Depends(auth)])
    def admin_actions(db: Session = Depends(session)) -> list[dict]:
        return [
            {
                "action_id": item.id,
                "actor_telegram_id": item.actor_telegram_id,
                "target_telegram_id": item.target_telegram_id,
                "action": item.action,
                "reference_id": item.reference_id,
                "details": item.details,
                "created_at": item.created_at.isoformat(),
            }
            for item in BillingService(db, provider).list_admin_actions()
        ]

    @app.get("/internal/v1/admin/customers", dependencies=[Depends(auth)])
    def admin_customer_search(
        query: str, db: Session = Depends(session)
    ) -> dict:
        item = BillingService(db, provider).find_customer(query)
        if item is None:
            raise HTTPException(status_code=404, detail="customer not found")
        return _customer(item, include_private=False)

    @app.post(
        "/internal/v1/admin/customers/{telegram_id}/suspend",
        dependencies=[Depends(auth)],
    )
    def admin_suspend(
        telegram_id: int,
        request: AdminSuspendRequest,
        db: Session = Depends(session),
    ) -> dict:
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
        return _customer(item, include_private=False)

    @app.post(
        "/internal/v1/test-payments/{order_id}/confirm",
        dependencies=[Depends(auth)],
    )
    def confirm_internal_test_payment(
        order_id: str,
        request: TestPaymentRequest,
        db: Session = Depends(session),
    ) -> dict:
        order = _authorized_test_order(config, db, order_id, request.telegram_id)
        confirmed = BillingService(db, provider).confirm_test_payment(
            order.id, provider.token(order.id)
        )
        return _order(confirmed)

    @app.get("/test-pay/{order_id}", response_class=HTMLResponse)
    def test_checkout(order_id: str, token: str) -> str:
        if not provider.verify(order_id, token):
            raise HTTPException(status_code=403, detail="invalid payment signature")
        confirm_url = (
            f"{config.public_url.rstrip('/')}/test-pay/{order_id}/confirm"
            f"?token={token}"
        )
        return (
            "<html><body><h1>BALAGAN test payment</h1>"
            f'<form method="post" action="{escape(confirm_url, quote=True)}">'
            '<button type="submit">Имитировать успешную оплату</button>'
            "</form></body></html>"
        )

    @app.post("/test-pay/{order_id}/confirm", response_class=HTMLResponse)
    def confirm(order_id: str, token: str, db: Session = Depends(session)) -> str:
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


def _authorized_test_order(
    config: Settings,
    db: Session,
    order_id: str,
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


def _order(order: Order, checkout_url: str | None = None) -> dict:
    return {
        "order_id": order.id,
        "status": order.status,
        "plan_code": order.plan_code,
        "amount_kopecks": order.amount_kopecks,
        "currency": order.currency,
        "checkout_url": checkout_url,
        "target_expires_at": order.target_expires_at,
    }


def _customer(customer: Customer, *, include_private: bool = True) -> dict:
    data = {
        "customer_id": customer.id,
        "telegram_id": customer.telegram_id,
        "username": customer.username,
        "full_name": customer.full_name,
        "core_user_id": customer.core_user_id,
        "entitlement_status": customer.entitlement_status,
        "entitlement_expires_at": customer.entitlement_expires_at,
        "has_subscription": bool(customer.subscription_url),
    }
    if include_private:
        data["subscription_url"] = customer.subscription_url
    return data

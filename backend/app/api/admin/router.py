"""
Административный API.

Все эндпоинты защищены заголовком X-Admin-Key.
Вызывается исключительно Telegram-ботом, не публичным клиентом.
"""
from fastapi import APIRouter, Depends

from app.api.admin.deps import require_admin_key
from app.api.admin.schemas import BanRequest, GrantRequest, StatsResponse
from app.api.schemas import SubscriptionResponse
from app.api.service_deps import AdminServiceDep

router = APIRouter(
    prefix="/admin",
    dependencies=[Depends(require_admin_key)],
    tags=["admin"],
)


@router.get("/stats", response_model=StatsResponse)
async def get_stats(admin_service: AdminServiceDep) -> dict:
    return await admin_service.get_stats()


@router.post("/subscriptions/grant", response_model=SubscriptionResponse, status_code=201)
async def grant_subscription(payload: GrantRequest, admin_service: AdminServiceDep) -> object:
    return await admin_service.grant_subscription(
        telegram_id=payload.telegram_id, days=payload.days
    )


@router.post("/users/ban", status_code=204)
async def ban_user(payload: BanRequest, admin_service: AdminServiceDep) -> None:
    await admin_service.ban_user(telegram_id=payload.telegram_id)


@router.post("/users/unban", status_code=204)
async def unban_user(payload: BanRequest, admin_service: AdminServiceDep) -> None:
    await admin_service.unban_user(telegram_id=payload.telegram_id)

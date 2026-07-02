from fastapi import APIRouter

from app.api.admin.router import router as admin_router
from app.api.v1 import payments, plans, subscriptions, tokens, users

router = APIRouter(prefix="/api/v1")

router.include_router(users.router, tags=["users"])
router.include_router(plans.router, tags=["plans"])
router.include_router(subscriptions.router, tags=["subscriptions"])
router.include_router(payments.router, tags=["payments"])
router.include_router(tokens.router, tags=["tokens"])
router.include_router(admin_router)

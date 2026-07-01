from fastapi import APIRouter

router = APIRouter(prefix="/api/v1")

# Роутеры подключаются здесь по мере реализации:
# from app.api.v1 import users, plans, subscriptions, payments, tokens
# router.include_router(users.router, tags=["users"])
# router.include_router(plans.router, tags=["plans"])
# router.include_router(subscriptions.router, tags=["subscriptions"])
# router.include_router(payments.router, tags=["payments"])
# router.include_router(tokens.router, tags=["tokens"])

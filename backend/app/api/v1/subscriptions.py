from fastapi import APIRouter

from app.api.schemas import SubscriptionResponse
from app.api.service_deps import SubscriptionServiceDep, UserServiceDep
from app.domain.exceptions import NoActiveSubscriptionError

router = APIRouter()


@router.get(
    "/users/{telegram_id}/subscription",
    response_model=SubscriptionResponse,
)
async def get_user_subscription(
    telegram_id: int,
    user_service: UserServiceDep,
    subscription_service: SubscriptionServiceDep,
) -> object:
    user = await user_service.get_by_telegram_id_or_raise(telegram_id)
    subscription = await subscription_service.get_active(user.id)
    if subscription is None:
        raise NoActiveSubscriptionError("active subscription not found")
    return subscription


@router.get(
    "/subscriptions/{telegram_id}",
    response_model=SubscriptionResponse,
    include_in_schema=False,
)
async def get_subscription_alias(
    telegram_id: int,
    user_service: UserServiceDep,
    subscription_service: SubscriptionServiceDep,
) -> object:
    return await get_user_subscription(
        telegram_id=telegram_id,
        user_service=user_service,
        subscription_service=subscription_service,
    )

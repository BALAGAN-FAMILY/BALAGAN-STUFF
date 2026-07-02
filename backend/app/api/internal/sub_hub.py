from fastapi import APIRouter

from app.api.internal.schemas import NodeBundleItem, SubscriptionBundleResponse
from app.api.service_deps import TokenServiceDep

router = APIRouter()


@router.get(
    "/subscription-bundle/{token}",
    response_model=SubscriptionBundleResponse,
)
async def get_subscription_bundle(
    token: str,
    token_service: TokenServiceDep,
) -> SubscriptionBundleResponse:
    data = await token_service.get_bundle_data(token)
    return SubscriptionBundleResponse(
        user_id=data["user_id"],
        expires_at=data["expires_at"],
        nodes=[NodeBundleItem(**node) for node in data["nodes"]],
    )

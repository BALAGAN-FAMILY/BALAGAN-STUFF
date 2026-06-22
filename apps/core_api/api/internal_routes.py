from fastapi import APIRouter, Request, Response

from apps.core_api.services.internal_health_service import InternalHealthService
from packages.contracts.internal import CoreSubscriptionsCheckResponse

router = APIRouter(prefix="/internal", tags=["internal"])


def get_internal_health_service(request: Request) -> InternalHealthService:
    return request.app.state.internal_health_service


@router.get("/check-subscriptions")
def check_subscriptions(
    request: Request,
    response: Response,
) -> CoreSubscriptionsCheckResponse:
    service = get_internal_health_service(request)
    result = service.check_subscriptions_api()
    if result.status == "error":
        response.status_code = 503
    return result

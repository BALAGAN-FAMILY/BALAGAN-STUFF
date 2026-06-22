from fastapi import APIRouter

from packages.common.health import build_health_payload
from packages.contracts.health import HealthResponse

router = APIRouter()


@router.get("/health")
def healthcheck() -> HealthResponse:
    return HealthResponse.model_validate(build_health_payload("subscriptions-api"))

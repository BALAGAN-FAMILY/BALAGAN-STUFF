from fastapi import APIRouter

from packages.common.health import build_health_payload
from packages.contracts.health import HealthResponse

router = APIRouter(prefix="/internal", tags=["internal"])


@router.get("/ping")
def internal_ping() -> HealthResponse:
    return HealthResponse.model_validate(build_health_payload("subscriptions-api"))

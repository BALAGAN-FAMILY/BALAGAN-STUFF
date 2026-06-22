from fastapi import APIRouter

from packages.common.health import build_health_payload

router = APIRouter()


@router.get("/health")
def healthcheck() -> dict[str, str]:
    return build_health_payload("subscriptions-api")

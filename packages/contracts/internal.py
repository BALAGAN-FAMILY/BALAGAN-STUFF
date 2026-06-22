from pydantic import BaseModel

from packages.contracts.health import HealthResponse


class CoreSubscriptionsCheckResponse(BaseModel):
    status: str
    service: str
    subscriptions_api: HealthResponse | None = None
    error: str | None = None

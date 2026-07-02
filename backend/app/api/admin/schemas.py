from pydantic import BaseModel


class StatsResponse(BaseModel):
    user_count: int
    active_subscription_count: int


class GrantRequest(BaseModel):
    telegram_id: int
    days: int


class BanRequest(BaseModel):
    telegram_id: int

import asyncio
from types import SimpleNamespace

from balagan_bot.config import Settings
from balagan_bot.main import notification_worker


class FakeBilling:
    def __init__(self, stop: asyncio.Event) -> None:
        self.stop = stop
        self.acknowledged: list[str] = []

    async def notifications(self) -> list[dict]:
        return [
            {
                "notification_id": "blocked",
                "telegram_id": 100,
                "kind": "entitlement.active",
                "payload": {
                    "subscription_url": "https://core.example/sub/blocked",
                    "expires_at": "2026-09-18T00:00:00+00:00",
                },
            },
            {
                "notification_id": "delivered",
                "telegram_id": 200,
                "kind": "entitlement.active",
                "payload": {
                    "subscription_url": "https://core.example/sub/delivered",
                    "expires_at": "2026-09-18T00:00:00+00:00",
                },
            },
        ]

    async def acknowledge(self, notification_id: str) -> None:
        self.acknowledged.append(notification_id)
        self.stop.set()


class FakeDashboard:
    async def show(self, bot, chat_id: int, *args, **kwargs) -> None:
        _ = bot, args, kwargs
        if chat_id == 100:
            raise OSError("user has not started the bot")


async def test_undeliverable_user_does_not_block_later_notifications() -> None:
    stop = asyncio.Event()
    billing = FakeBilling(stop)
    settings = Settings(
        token="synthetic-token",  # noqa: S106
        billing_service_key="synthetic-key",
        admin_ids=[],
        ui_state_path=":memory:",
    )
    await notification_worker(
        SimpleNamespace(),
        billing,  # type: ignore[arg-type]
        FakeDashboard(),  # type: ignore[arg-type]
        settings,
        stop,
        0.5,
    )
    assert billing.acknowledged == ["delivered"]

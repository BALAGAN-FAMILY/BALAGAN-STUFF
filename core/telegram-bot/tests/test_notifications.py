import asyncio
from types import SimpleNamespace

from aiogram.exceptions import TelegramBadRequest

from balagan_bot.config import Settings
from balagan_bot.main import deliver_notification, notification_worker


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


async def test_chat_not_found_is_acknowledged_and_not_retried() -> None:
    class MissingChatBilling:
        def __init__(self, stop: asyncio.Event) -> None:
            self.stop = stop
            self.acknowledged: list[str] = []

        async def notifications(self) -> list[dict]:
            return [
                {
                    "notification_id": "missing-chat",
                    "telegram_id": 100,
                    "kind": "entitlement.active",
                    "payload": {
                        "subscription_url": "https://core.example/sub/missing",
                        "expires_at": "2026-09-18T00:00:00+00:00",
                    },
                }
            ]

        async def acknowledge(self, notification_id: str) -> None:
            self.acknowledged.append(notification_id)
            self.stop.set()

    class MissingChatDashboard:
        async def show(self, *_args, **_kwargs) -> None:
            raise TelegramBadRequest(
                method=SimpleNamespace(), message="Bad Request: chat not found"
            )

    stop = asyncio.Event()
    billing = MissingChatBilling(stop)
    settings = Settings(
        token="synthetic-token",  # noqa: S106
        billing_service_key="synthetic-key",
        ui_state_path=":memory:",
    )
    await notification_worker(
        SimpleNamespace(),
        billing,  # type: ignore[arg-type]
        MissingChatDashboard(),  # type: ignore[arg-type]
        settings,
        stop,
        0.5,
    )
    assert billing.acknowledged == ["missing-chat"]


async def test_expiry_reminder_is_sent_as_separate_message() -> None:
    class ReminderBot:
        def __init__(self) -> None:
            self.messages: list[tuple[int, str]] = []

        async def send_message(self, telegram_id: int, text: str) -> None:
            self.messages.append((telegram_id, text))

    class ReminderBilling:
        def __init__(self) -> None:
            self.acknowledged: list[int] = []

        async def acknowledge(self, notification_id: int) -> None:
            self.acknowledged.append(notification_id)

    bot = ReminderBot()
    billing = ReminderBilling()
    await deliver_notification(
        bot,  # type: ignore[arg-type]
        billing,  # type: ignore[arg-type]
        FakeDashboard(),  # type: ignore[arg-type]
        SimpleNamespace(),  # type: ignore[arg-type]
        {
            "notification_id": 42,
            "telegram_id": 123456789,
            "kind": "subscription.expiring.6h",
            "payload": {"hours_left": 6},
        },
    )
    assert bot.messages == [
        (
            123456789,
            "⏰ <b>Срок подписки скоро закончится</b>\n\n"
            "До окончания осталось: <b>6 часов</b>.\n"
            "Откройте раздел «Подписки», чтобы продлить доступ.",
        )
    ]
    assert billing.acknowledged == [42]

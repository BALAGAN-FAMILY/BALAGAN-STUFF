import asyncio
from types import SimpleNamespace

import pytest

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


async def test_reissue_and_overage_notifications_are_sent_and_acknowledged() -> None:
    class Bot:
        def __init__(self) -> None:
            self.messages = []

        async def send_message(self, telegram_id, text, **kwargs) -> None:
            self.messages.append((telegram_id, text, kwargs))

    class Billing:
        def __init__(self) -> None:
            self.ids = []

        async def acknowledge(self, notification_id) -> None:
            self.ids.append(notification_id)

    bot, billing = Bot(), Billing()
    for notification in [
        {
            "notification_id": 1,
            "telegram_id": 202,
            "kind": "device.overage",
            "payload": {
                "telegram_id": 101,
                "username": "buyer",
                "subscription_id": 91,
                "device_count": 6,
                "device_limit": 5,
            },
        },
        {
            "notification_id": 2,
            "telegram_id": 101,
            "kind": "subscription.reissued",
            "payload": {
                "old_subscription_id": 3,
                "new_subscription_id": 4,
                "subscription_url": "https://edge.example/subscription/new-token",
                "retire_at": "2026-10-14T20:00:00+00:00",
            },
        },
    ]:
        await deliver_notification(
            bot, billing, FakeDashboard(), SimpleNamespace(), notification
        )
    assert billing.ids == [1, 2]
    assert "6/5" in bot.messages[0][1]
    assert "new-token" in bot.messages[1][1]
    copy_button = bot.messages[1][2]["reply_markup"].inline_keyboard[0][0]
    assert copy_button.copy_text.text.endswith("/new-token")

    with pytest.raises(ValueError):
        await deliver_notification(
            bot,
            billing,
            FakeDashboard(),
            SimpleNamespace(),
            {
                "notification_id": 3,
                "telegram_id": 101,
                "kind": "unknown",
                "payload": {},
            },
        )
    assert billing.ids == [1, 2]

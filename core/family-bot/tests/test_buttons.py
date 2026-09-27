from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from aiogram import Bot, Dispatcher
from aiogram.types import CallbackQuery, Chat, Message, Update, User

from family_bot.config import Settings
from family_bot.main import (
    CREATE_BUTTON,
    LIST_BUTTON,
    CreateFlow,
    build_router,
    confirm_buttons,
    menu,
)


def handler(router, name: str):
    return next(
        item.callback
        for item in router.message.handlers
        if item.callback.__name__ == name
    )


def callback_handler(router, name: str):
    return next(
        item.callback
        for item in router.callback_query.handlers
        if item.callback.__name__ == name
    )


def test_menu_and_confirmation_buttons() -> None:
    assert [row[0].text for row in menu().keyboard] == [CREATE_BUTTON, LIST_BUTTON]
    callbacks = [
        button.callback_data for button in confirm_buttons(42).inline_keyboard[0]
    ]
    assert callbacks == ["family:confirm:42", "family:cancel:42"]


@pytest.mark.asyncio
@pytest.mark.parametrize("admin_id", [123, 456])
async def test_create_and_list_through_buttons(admin_id: int) -> None:
    core = SimpleNamespace(
        create=AsyncMock(
            return_value={
                "subscription_id": 42,
                "label": "mama",
                "subscription_url": "https://edge.example/subscription/secret",
            }
        ),
        list=AsyncMock(
            return_value=[
                {
                    "subscription_id": 42,
                    "label": "mama",
                    "status": "active",
                    "subscription_url": "https://edge.example/subscription/secret",
                }
            ]
        ),
    )
    router = build_router(
        Settings(token="token", core_api_key="key", admin_ids="123,456"),  # noqa: S106
        core,
    )
    message = MagicMock()
    message.chat.type = "private"
    message.from_user.id = admin_id
    message.text = CREATE_BUTTON
    message.answer = AsyncMock()
    state = SimpleNamespace(clear=AsyncMock(), set_state=AsyncMock())

    await handler(router, "create")(message, state)
    state.set_state.assert_awaited_once_with(CreateFlow.label)
    core.create.assert_not_awaited()

    message.text = "mama"
    await handler(router, "create_from_label")(message, state)
    core.create.assert_awaited_once_with("mama", actor_telegram_id=admin_id)
    assert "https://edge.example" in message.answer.await_args.args[0]
    created_markup = message.answer.await_args.kwargs["reply_markup"]
    assert (
        created_markup.inline_keyboard[0][0].copy_text.text
        == "https://edge.example/subscription/secret"
    )
    assert len(created_markup.inline_keyboard) == 1

    await handler(router, "list_items")(message, state)
    core.list.assert_awaited_once_with(actor_telegram_id=admin_id)
    markup = message.answer.await_args.kwargs["reply_markup"]
    assert (
        markup.inline_keyboard[0][0].copy_text.text
        == "https://edge.example/subscription/secret"
    )
    assert markup.inline_keyboard[1][0].callback_data == "family:revoke:42"


@pytest.mark.asyncio
async def test_revoked_subscription_has_no_copy_button() -> None:
    core = SimpleNamespace(
        list=AsyncMock(
            return_value=[
                {
                    "subscription_id": 42,
                    "label": "mama",
                    "status": "deleted",
                    "subscription_url": None,
                }
            ]
        )
    )
    router = build_router(
        Settings(token="token", core_api_key="key", admin_ids="123"),  # noqa: S106
        core,
    )
    message = MagicMock()
    message.chat.type = "private"
    message.from_user.id = 123
    message.answer = AsyncMock()
    state = SimpleNamespace(clear=AsyncMock())

    await handler(router, "list_items")(message, state)
    assert message.answer.await_args.kwargs["reply_markup"] is None


@pytest.mark.asyncio
async def test_revoke_requires_confirmation_and_admin(monkeypatch) -> None:
    core = SimpleNamespace(
        revoke=AsyncMock(return_value={"subscription_id": 42, "label": "mama"})
    )
    router = build_router(
        Settings(token="token", core_api_key="key", admin_ids="123"),  # noqa: S106
        core,
    )
    answer = AsyncMock()
    edit_text = AsyncMock()
    edit_reply_markup = AsyncMock()
    monkeypatch.setattr(Message, "answer", answer)
    monkeypatch.setattr(Message, "edit_text", edit_text)
    monkeypatch.setattr(Message, "edit_reply_markup", edit_reply_markup)
    message = Message(
        message_id=1,
        date=datetime.now(UTC),
        chat=Chat(id=123, type="private"),
    )
    user = User(id=123, is_bot=False, first_name="Admin")

    def call(data: str, actor: User = user) -> CallbackQuery:
        return CallbackQuery(
            id="1", from_user=actor, chat_instance="1", message=message, data=data
        )

    unauthorized = call(
        "family:confirm:42", User(id=999, is_bot=False, first_name="Other")
    )
    monkeypatch.setattr(CallbackQuery, "answer", AsyncMock())
    await callback_handler(router, "revoke_confirm")(unauthorized)
    core.revoke.assert_not_awaited()

    await callback_handler(router, "revoke_prompt")(call("family:revoke:42"))
    core.revoke.assert_not_awaited()
    button = answer.await_args.kwargs["reply_markup"].inline_keyboard[0][0]
    assert button.callback_data == "family:confirm:42"

    await callback_handler(router, "revoke_cancel")(call("family:cancel:42"))
    core.revoke.assert_not_awaited()

    await callback_handler(router, "revoke_confirm")(call("family:confirm:42"))
    core.revoke.assert_awaited_once_with(42, actor_telegram_id=123)
    assert "отозвана" in edit_text.await_args.args[0]


@pytest.mark.asyncio
async def test_dispatcher_routes_button_then_label(monkeypatch) -> None:
    core = SimpleNamespace(
        create=AsyncMock(
            return_value={
                "subscription_id": 42,
                "label": "papa",
                "subscription_url": "https://edge.example/subscription/secret",
            }
        )
    )
    dispatcher = Dispatcher()
    dispatcher.include_router(
        build_router(
            Settings(token="token", core_api_key="key", admin_ids="123"),  # noqa: S106
            core,
        )
    )
    sent = AsyncMock()
    monkeypatch.setattr(Bot, "__call__", sent)
    bot = Bot("123456:ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghi")  # noqa: S106
    try:
        for update_id, body in enumerate((CREATE_BUTTON, "papa"), start=1):
            message = Message(
                message_id=update_id,
                date=datetime.now(UTC),
                chat=Chat(id=123, type="private"),
                from_user=User(id=123, is_bot=False, first_name="Admin"),
                text=body,
            )
            await dispatcher.feed_update(
                bot, Update(update_id=update_id, message=message)
            )
        core.create.assert_awaited_once_with("papa", actor_telegram_id=123)
        assert sent.await_count == 2
    finally:
        await bot.session.close()

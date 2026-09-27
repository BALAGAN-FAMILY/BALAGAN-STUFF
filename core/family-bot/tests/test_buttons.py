from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from aiogram import Bot, Dispatcher
from aiogram.exceptions import TelegramBadRequest, TelegramNetworkError
from aiogram.methods import AnswerCallbackQuery, DeleteMessage, GetMe, SendMessage
from aiogram.types import CallbackQuery, Chat, Message, Update, User

from family_bot.chat_ui import ChatUI
from family_bot.config import Settings
from family_bot.core_client import FamilyApiError
from family_bot.main import CREATE_BUTTON, LIST_BUTTON, build_router


def item(subscription_id=42, label="mama", status="active"):
    return {
        "subscription_id": subscription_id,
        "label": label,
        "status": status,
        "subscription_url": f"https://edge.example/subscription/token-{subscription_id}"
        if status == "active"
        else None,
    }


class Harness:
    def __init__(self, monkeypatch, state_path=":memory:"):
        self.settings = Settings(token="token", core_api_key="key", admin_ids="123,456")  # noqa: S106
        self.core = SimpleNamespace(
            create=AsyncMock(return_value=item()),
            list=AsyncMock(return_value=[item(), item(43, "papa")]),
            get=AsyncMock(return_value=item()),
            revoke=AsyncMock(return_value=item(status="deleted")),
        )
        self.bot = Bot("123456:ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghi")  # noqa: S106
        self.bot_user = User(
            id=123456, is_bot=True, first_name="Family", username="family_test_bot"
        )
        self.calls = []
        self.latest = {}
        self.sequence = 0
        self.outgoing = 1000
        self.fail_delete = False
        self.fail_send = False
        self.ui = ChatUI(state_path)
        self.reset_dispatcher()

        async def api(bot, method, **kwargs):
            self.calls.append(method)
            if isinstance(method, GetMe):
                return self.bot_user
            if isinstance(method, SendMessage):
                if self.fail_send:
                    raise TelegramNetworkError(
                        method=method, message="test network failure"
                    )
                self.outgoing += 1
                message = Message(
                    message_id=self.outgoing,
                    date=datetime.now(UTC),
                    chat=Chat(id=method.chat_id, type="private"),
                    from_user=self.bot_user,
                    text=method.text,
                    reply_markup=method.reply_markup
                    if hasattr(method.reply_markup, "inline_keyboard")
                    else None,
                ).as_(bot)
                self.latest[method.chat_id] = message
                return message
            if isinstance(method, DeleteMessage) and self.fail_delete:
                raise TelegramBadRequest(
                    method=method, message="message can't be deleted"
                )
            assert isinstance(method, (DeleteMessage, AnswerCallbackQuery))
            return True

        monkeypatch.setattr(Bot, "__call__", api)

    def reset_dispatcher(self):
        self.dispatcher = Dispatcher()
        self.dispatcher.include_router(build_router(self.settings, self.core, self.ui))

    async def message(self, text, actor=123):
        self.sequence += 1
        message = Message(
            message_id=self.sequence,
            date=datetime.now(UTC),
            chat=Chat(id=actor, type="private"),
            from_user=User(id=actor, is_bot=False, first_name="Admin"),
            text=text,
        )
        await self.dispatcher.feed_update(
            self.bot, Update(update_id=self.sequence, message=message)
        )
        return message.message_id

    async def callback(self, data, actor=123):
        self.sequence += 1
        message = self.latest.get(actor) or Message(
            message_id=999,
            date=datetime.now(UTC),
            chat=Chat(id=actor, type="private"),
            from_user=self.bot_user,
            text="old button",
        )
        call = CallbackQuery(
            id=str(self.sequence),
            from_user=User(id=actor, is_bot=False, first_name="Admin"),
            chat_instance=str(actor),
            message=message,
            data=data,
        )
        await self.dispatcher.feed_update(
            self.bot, Update(update_id=self.sequence, callback_query=call)
        )

    @property
    def sent(self):
        return [call for call in self.calls if isinstance(call, SendMessage)]

    @property
    def deleted(self):
        return [
            (call.chat_id, call.message_id)
            for call in self.calls
            if isinstance(call, DeleteMessage)
        ]

    async def close(self):
        self.ui.close()
        await self.bot.session.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("actor", [123, 456])
async def test_list_then_selected_card_and_back(monkeypatch, actor):
    h = Harness(monkeypatch)
    try:
        await h.message(LIST_BUTTON, actor)
        h.core.list.assert_awaited_once_with(actor_telegram_id=actor)
        listing = h.sent[-1]
        assert len(h.sent) == 1
        assert "https://" not in listing.model_dump_json(
            include={"text", "reply_markup"}
        )
        assert [
            row[0].callback_data for row in listing.reply_markup.inline_keyboard
        ] == ["family:show:42", "family:show:43"]
        previous = h.latest[actor].message_id
        await h.callback("family:show:42", actor)
        h.core.get.assert_awaited_once_with(42, actor_telegram_id=actor)
        assert "token-42" in h.sent[-1].text
        assert "token-43" not in h.sent[-1].model_dump_json(
            include={"text", "reply_markup"}
        )
        assert (
            h.sent[-1].reply_markup.inline_keyboard[0][0].copy_text.text
            == item()["subscription_url"]
        )
        assert (actor, previous) in h.deleted
        await h.callback("family:list:0", actor)
        assert "https://" not in h.sent[-1].model_dump_json(
            include={"text", "reply_markup"}
        )
    finally:
        await h.close()


@pytest.mark.asyncio
async def test_create_reads_label_before_deleting_messages(monkeypatch):
    h = Harness(monkeypatch)
    try:
        prompt_id = await h.message(CREATE_BUTTON)
        old_screen = h.latest[123].message_id
        label_id = await h.message("mama")
        h.core.create.assert_awaited_once_with("mama", actor_telegram_id=123)
        assert "token-42" in h.sent[-1].text
        assert {(123, prompt_id), (123, label_id), (123, old_screen)} <= set(h.deleted)
        order = [type(call) for call in h.calls]
        assert order == [
            SendMessage,
            DeleteMessage,
            SendMessage,
            DeleteMessage,
            DeleteMessage,
        ]
    finally:
        await h.close()


@pytest.mark.asyncio
async def test_revoke_confirm_cancel_and_owner_check(monkeypatch):
    h = Harness(monkeypatch)
    try:
        await h.callback("family:revoke:42")
        h.core.get.assert_awaited_once_with(42, actor_telegram_id=123)
        h.core.revoke.assert_not_awaited()
        assert "Да, отозвать" == h.sent[-1].reply_markup.inline_keyboard[0][0].text
        await h.callback("family:cancel:42")
        h.core.revoke.assert_not_awaited()
        await h.callback("family:confirm:42")
        h.core.revoke.assert_awaited_once_with(42, actor_telegram_id=123)
        assert "Отозвана" in h.sent[-1].text
        assert all(
            b.copy_text is None
            for row in h.sent[-1].reply_markup.inline_keyboard
            for b in row
        )
        h.core.get.side_effect = FamilyApiError(404)
        await h.callback("family:show:42", actor=456)
        assert "не принадлежит" in h.sent[-1].text
        assert "https://" not in h.sent[-1].model_dump_json(
            include={"text", "reply_markup"}
        )
        h.core.get.assert_awaited_with(42, actor_telegram_id=456)
        h.core.revoke.side_effect = FamilyApiError(404)
        await h.callback("family:confirm:42", actor=456)
        h.core.revoke.assert_awaited_with(42, actor_telegram_id=456)
        assert "не принадлежит" in h.sent[-1].text
    finally:
        await h.close()


@pytest.mark.asyncio
async def test_pagination_and_foreign_admin_rejection(monkeypatch):
    h = Harness(monkeypatch)
    try:
        h.core.list.return_value = [item(i, f"relative-{i}") for i in range(1, 24)]
        await h.message(LIST_BUTTON)
        assert "Страница 1 из 3" in h.sent[-1].text
        assert len(h.sent[-1].reply_markup.inline_keyboard) == 11
        await h.callback("family:list:2")
        assert "Страница 3 из 3" in h.sent[-1].text
        before = len(h.sent)
        await h.message(LIST_BUTTON, actor=999)
        await h.callback("family:confirm:42", actor=999)
        assert len(h.sent) == before
        h.core.revoke.assert_not_awaited()
        assert not any(chat == 999 for chat, _ in h.deleted)
    finally:
        await h.close()


@pytest.mark.asyncio
async def test_cleanup_persists_across_restart_and_is_per_chat(monkeypatch, tmp_path):
    path = tmp_path / "ui.sqlite3"
    h = Harness(monkeypatch, path)
    try:
        await h.message("/start", actor=123)
        first = h.latest[123].message_id
        await h.message("/start", actor=456)
        second = h.latest[456].message_id
        assert (123, first) not in h.deleted
        h.ui.close()
        h.ui = ChatUI(path)
        h.reset_dispatcher()
        await h.message(LIST_BUTTON, actor=123)
        assert (123, first) in h.deleted
        assert (456, second) not in h.deleted
    finally:
        await h.close()


@pytest.mark.asyncio
async def test_cleanup_errors_do_not_break_new_screen(monkeypatch):
    h = Harness(monkeypatch)
    try:
        await h.message("/start")
        h.fail_delete = True
        await h.message(LIST_BUTTON)
        await h.callback("family:show:42")
        assert "token-42" in h.sent[-1].text
    finally:
        await h.close()


@pytest.mark.asyncio
async def test_failed_send_preserves_previous_screen(monkeypatch):
    h = Harness(monkeypatch)
    try:
        await h.message("/start")
        previous = h.latest[123].message_id
        h.fail_send = True
        with pytest.raises(TelegramNetworkError):
            await h.message(LIST_BUTTON)
        assert (123, previous) not in h.deleted
    finally:
        await h.close()

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace

from balagan_bot.dashboard import Dashboard, MessagePair
from balagan_bot.main import PUBLIC_COMMANDS, sync_profile
from balagan_bot.texts import PRE_START_DESCRIPTION


@dataclass
class FakeSentMessage:
    bot: FakeBot
    chat_id: int
    message_id: int

    @property
    def chat(self):
        return SimpleNamespace(id=self.chat_id)

    async def answer(self, text, reply_markup=None):
        return await self.bot.send_message(self.chat_id, text, reply_markup)

    async def edit_text(self, text, reply_markup=None):
        await self.bot.edit_message_text(
            chat_id=self.chat_id,
            message_id=self.message_id,
            text=text,
            reply_markup=reply_markup,
        )


class FakeBot:
    def __init__(self) -> None:
        self.next_message_id = 1
        self.sent: list[tuple[int, int, str]] = []
        self.edited: list[tuple[int, int, str]] = []
        self.deleted: list[tuple[int, int]] = []
        self.description: str | None = None
        self.commands = None
        self.menu_button = None

    async def send_message(self, chat_id, text, reply_markup=None):
        _ = reply_markup
        message = FakeSentMessage(self, chat_id, self.next_message_id)
        self.next_message_id += 1
        self.sent.append((chat_id, message.message_id, text))
        return message

    async def edit_message_text(
        self, *, chat_id, message_id, text, reply_markup=None
    ) -> None:
        _ = reply_markup
        self.edited.append((chat_id, message_id, text))

    async def delete_message(self, chat_id, message_id) -> None:
        self.deleted.append((chat_id, message_id))

    async def set_my_description(self, description: str) -> None:
        self.description = description

    async def set_my_commands(self, commands) -> None:
        self.commands = commands

    async def set_chat_menu_button(self, *, menu_button) -> None:
        self.menu_button = menu_button


async def test_dashboard_keeps_one_message_across_restart(tmp_path: Path) -> None:
    path = tmp_path / "ui-state.sqlite3"
    bot = FakeBot()
    incoming = FakeSentMessage(bot, 123, 100)
    dashboard = Dashboard(str(path))
    await dashboard.reset(
        incoming,
        123,
        current_text="Главное меню",
    )
    first = dashboard.get(123)
    assert first is not None
    assert len(bot.sent) == 1
    assert first.welcome_message_id == first.current_message_id

    restarted = Dashboard(str(path))
    await restarted.show_from_message(incoming, 123, "Мой VPN")
    assert len(bot.sent) == 2
    assert bot.edited == []
    assert bot.deleted == [(123, first.current_message_id)]

    await restarted.reset(
        incoming,
        123,
        current_text="Главное меню снова",
    )
    assert bot.deleted == [(123, 1), (123, 2)]
    assert len(bot.sent) == 3
    second = restarted.get(123)
    assert second is not None
    assert second.current_message_id != first.current_message_id
    assert second.welcome_message_id == second.current_message_id


async def test_notification_bootstraps_single_message(
    tmp_path: Path,
) -> None:
    bot = FakeBot()
    dashboard = Dashboard(str(tmp_path / "ui-state.sqlite3"))
    await dashboard.show(
        bot,
        456,
        456,
        "VPN готов",
    )
    assert [item[2] for item in bot.sent] == ["VPN готов"]

    await dashboard.show(bot, 456, 456, "Подписка продлена")
    assert len(bot.sent) == 1
    pair = dashboard.get(456)
    assert pair is not None
    assert bot.edited[-1] == (456, pair.current_message_id, "Подписка продлена")


async def test_reset_migrates_old_pair_to_single_current_message(
    tmp_path: Path,
) -> None:
    bot = FakeBot()
    incoming = FakeSentMessage(bot, 789, 100)
    dashboard = Dashboard(str(tmp_path / "ui-state.sqlite3"))
    dashboard._save(MessagePair(789, 789, 10, 11))

    await dashboard.reset(incoming, 789, current_text="Главное меню")

    assert set(bot.deleted) == {(789, 10), (789, 11)}
    assert bot.edited == []
    assert bot.sent[-1][2] == "Главное меню"
    stored = dashboard.get(789)
    assert stored is not None
    assert stored.welcome_message_id == stored.current_message_id == 1


async def test_locally_hidden_but_editable_menu_gets_fresh_reply(tmp_path: Path):
    bot = FakeBot()
    dashboard = Dashboard(str(tmp_path / "ui-state.sqlite3"))
    dashboard._save(MessagePair(123, 123, 50, 50))
    # FakeBot accepts edits of any ID, just like an old message hidden locally.
    await dashboard.show_from_message(FakeSentMessage(bot, 123, 100), 123, "Меню")
    assert bot.edited == []
    assert bot.sent == [(123, 1, "Меню")]
    assert dashboard.get(123).current_message_id == 1


async def test_callback_still_edits_visible_dashboard(tmp_path: Path):
    bot = FakeBot()
    dashboard = Dashboard(str(tmp_path / "ui-state.sqlite3"))
    dashboard._save(MessagePair(123, 123, 50, 50))
    await dashboard.show_from_callback(FakeSentMessage(bot, 123, 50), 123, "Тарифы")
    assert bot.sent == []
    assert bot.edited == [(123, 50, "Тарифы")]


async def test_profile_description_is_synchronized() -> None:
    bot = FakeBot()
    await sync_profile(bot)  # type: ignore[arg-type]
    assert bot.description == PRE_START_DESCRIPTION
    assert bot.commands == PUBLIC_COMMANDS
    assert [command.command for command in bot.commands] == [
        "start",
        "menu",
        "subscriptions",
        "plans",
        "promo",
        "help",
        "support",
    ]
    assert bot.menu_button.type == "commands"


def test_only_out_of_band_notifications_send_parallel_bot_messages() -> None:
    package = Path(__file__).parents[1] / "src" / "balagan_bot"
    handlers = (package / "handlers.py").read_text()
    main = (package / "main.py").read_text()
    assert "message.answer(" not in handlers
    assert main.count("bot.send_message(") == 1

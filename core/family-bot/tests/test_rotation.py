import asyncio
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import UUID

import pytest
from aiogram import Dispatcher
from aiogram.exceptions import TelegramNetworkError
from aiogram.methods import AnswerCallbackQuery, SendMessage
from aiogram.types import CallbackQuery, Chat, Message, Update, User
from test_buttons import Harness

from family_bot import main as main_module
from family_bot.chat_ui import ChatUI
from family_bot.core_client import FamilyApiError
from family_bot.main import CREATE_BUTTON, build_router, menu
from family_bot.rotation import ROTATE_BUTTON, RotationUX, operation, rotation_card

OP_ID = str(UUID(int=1))
NEXT_ID = str(UUID(int=2))
TEST_URL = "https://preview.example/sub/temporary-credential"
ADMINS = (123, 456, 789)


def rotation(stage="confirmation", operation_id=OP_ID, **fields):
    return {
        "id": operation_id,
        "stage": stage,
        "test_subscription_url": TEST_URL if stage == "awaiting_test" else None,
        "old_retirement_mode": "managed",
        "can_retry": stage == "rejected",
        **fields,
    }


def callbacks(markup):
    return {
        b.callback_data
        for row in markup.inline_keyboard
        for b in row
        if b.callback_data
    }


class RotationHarness(Harness):
    def __init__(self, monkeypatch, state_path=":memory:"):
        super().__init__(monkeypatch, state_path)
        self.settings.admin_ids = ",".join(map(str, ADMINS))
        self.op = None

        async def current(**kwargs):
            return self.op

        async def get(operation_id, **kwargs):
            if self.op is None or self.op["id"] != operation_id:
                raise FamilyApiError(404)
            return self.op

        async def prepare(**kwargs):
            if self.op is None or self.op["stage"] in {"complete", "cancelled"}:
                self.op = rotation()
            return self.op

        async def transition(stage, operation_id, **kwargs):
            self.op = rotation(stage, operation_id)
            return self.op

        async def retry(operation_id, **kwargs):
            self.op = rotation(operation_id=NEXT_ID)
            return self.op

        self.core.current_rotation = AsyncMock(side_effect=current)
        self.core.get_rotation = AsyncMock(side_effect=get)
        self.core.prepare_rotation = AsyncMock(side_effect=prepare)
        self.core.retry_rotation = AsyncMock(side_effect=retry)

        async def recover(operation_id, **kwargs):
            return await transition(
                "rolling_back" if self.op.get("switched_at") else "cleanup",
                operation_id,
                **kwargs,
            )

        self.core.recover_rotation = AsyncMock(side_effect=recover)
        for action, stage in {
            "start": "queued",
            "approve": "migrating",
            "reject": "cleanup",
            "cancel": "cancelled",
        }.items():

            async def change(operation_id, _stage=stage, **kwargs):
                return await transition(_stage, operation_id, **kwargs)

            setattr(self.core, f"{action}_rotation", AsyncMock(side_effect=change))
        self.reset_dispatcher()

    def reset_dispatcher(self):
        self.rotation = RotationUX(self.settings, self.core, self.ui, menu)
        self.dispatcher = Dispatcher()
        self.dispatcher.include_router(
            build_router(self.settings, self.core, self.ui, self.rotation)
        )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "switched_at,stage",
    [
        (None, "cleanup"),
        ("2026-12-01T12:00:00Z", "rolling_back"),
    ],
)
async def test_failed_recovery_needs_separate_confirmation_no_new_vps(
    monkeypatch,
    switched_at,
    stage,
):
    h = RotationHarness(monkeypatch)
    try:
        h.op = rotation("failed", switched_at=switched_at)
        await h.message(ROTATE_BUTTON, 789)
        assert f"rotation:recover:{OP_ID}" in callbacks(h.sent[-1].reply_markup)
        h.core.recover_rotation.assert_not_awaited()
        await h.callback(f"rotation:recover:{OP_ID}", 789)
        assert "Подтвердить восстановление" in h.sent[-1].text
        assert ("откат" in h.sent[-1].text) == bool(switched_at)
        assert "Новая VPS не создаётся" in h.sent[-1].text
        assert f"rotation:recover_confirm:{OP_ID}" in callbacks(h.sent[-1].reply_markup)
        h.core.recover_rotation.assert_not_awaited()
        await h.callback(f"rotation:recover_confirm:{OP_ID}", 789)
        h.core.recover_rotation.assert_awaited_once_with(OP_ID, actor_telegram_id=789)
        assert h.op["stage"] == stage
        await h.callback(f"rotation:recover_confirm:{OP_ID}", 123)
        assert h.core.recover_rotation.await_count == 1
        for action in (
            "create",
            "prepare_rotation",
            "start_rotation",
            "retry_rotation",
        ):
            getattr(h.core, action).assert_not_awaited()
    finally:
        await h.close()


@pytest.mark.asyncio
async def test_recovery_confirmation_cannot_be_reused_for_new_rollback_or_operation(
    monkeypatch,
):
    h = RotationHarness(monkeypatch)
    try:
        h.op = rotation("failed")
        await h.callback(f"rotation:recover:{OP_ID}")
        h.op = rotation("failed", switched_at="2026-12-01T12:00:00Z")
        await h.callback(f"rotation:recover_confirm:{OP_ID}")
        h.core.recover_rotation.assert_not_awaited()
        assert "откат" in h.sent[-1].text
        h.op = rotation("failed", operation_id=NEXT_ID)
        await h.callback(f"rotation:recover_confirm:{NEXT_ID}")
        h.core.recover_rotation.assert_not_awaited()
        assert f"rotation:recover_confirm:{NEXT_ID}" in callbacks(
            h.sent[-1].reply_markup
        )
    finally:
        await h.close()


@pytest.mark.asyncio
async def test_direct_confirmation_and_other_admin_require_own_recovery_prompt(
    monkeypatch,
):
    h = RotationHarness(monkeypatch)
    try:
        h.op = rotation("failed", switched_at="2026-12-01T12:00:00Z")
        await h.callback(f"rotation:recover_confirm:{OP_ID}")
        h.core.recover_rotation.assert_not_awaited()
        await h.callback(f"rotation:recover_confirm:{OP_ID}", 456)
        h.core.recover_rotation.assert_not_awaited()
        assert "откат" in h.sent[-1].text
        await h.callback(f"rotation:leave:{OP_ID}", 456)
        await h.callback(f"rotation:recover_confirm:{OP_ID}", 456)
        h.core.recover_rotation.assert_not_awaited()
        h.core.cancel_rotation.assert_not_awaited()
        h.core.prepare_rotation.assert_not_awaited()
        assert h.op["stage"] == "failed"
    finally:
        await h.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("stage", ["queued", "cleanup", "rolling_back", "complete"])
async def test_stale_recovery_actions_only_render_current_stage(monkeypatch, stage):
    h = RotationHarness(monkeypatch)
    try:
        h.op = rotation("failed")
        await h.callback(f"rotation:recover:{OP_ID}")
        h.op = rotation(stage)
        await h.callback(f"rotation:recover_confirm:{OP_ID}")
        await h.callback(f"rotation:recover:{OP_ID}")
        h.core.recover_rotation.assert_not_awaited()
        assert f"rotation:recover_confirm:{OP_ID}" not in callbacks(
            h.sent[-1].reply_markup
        )
    finally:
        await h.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("actor", ADMINS)
async def test_rotation_menu_prepares_without_starting_and_clears_label_flow(
    monkeypatch,
    actor,
):
    h = RotationHarness(monkeypatch)
    try:
        await h.message("/start", actor)
        assert ROTATE_BUTTON in {
            b.text for row in h.sent[-1].reply_markup.keyboard for b in row
        }
        await h.message(CREATE_BUTTON, actor)
        await h.message(ROTATE_BUTTON, actor)
        h.core.prepare_rotation.assert_awaited_once_with(actor_telegram_id=actor)
        h.core.start_rotation.assert_not_awaited()
        h.core.create.assert_not_awaited()
        assert "расходов нет" in h.sent[-1].text
        assert "плату" in h.sent[-1].text
        assert f"rotation:start:{OP_ID}" in callbacks(h.sent[-1].reply_markup)
        await h.callback(f"rotation:show:{OP_ID}", actor)
        h.core.start_rotation.assert_not_awaited()
        await h.callback(f"rotation:start:{OP_ID}", actor)
        h.core.start_rotation.assert_awaited_once_with(OP_ID, actor_telegram_id=actor)
        assert "в очереди" in h.sent[-1].text
        await h.callback(f"rotation:start:{OP_ID}", actor)
        assert h.core.start_rotation.await_count == 1
    finally:
        await h.close()


@pytest.mark.asyncio
async def test_shared_operation_visible_to_all_admins_and_one_start(monkeypatch):
    h = RotationHarness(monkeypatch)
    try:
        h.op = rotation()
        for actor in ADMINS:
            await h.message(ROTATE_BUTTON, actor)
            h.core.current_rotation.assert_awaited_with(actor_telegram_id=actor)
            assert f"rotation:start:{OP_ID}" in callbacks(h.sent[-1].reply_markup)
        await asyncio.gather(
            *(h.callback(f"rotation:start:{OP_ID}", actor) for actor in ADMINS)
        )
        assert h.core.start_rotation.await_count == 1
        h.core.prepare_rotation.assert_not_awaited()
    finally:
        await h.close()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "action,stage", [("approve", "migrating"), ("reject", "cleanup")]
)
async def test_ready_notification_then_test_decision_and_cleanup(
    monkeypatch, action, stage
):
    h = RotationHarness(monkeypatch)
    try:
        h.op = rotation("awaiting_test")
        await h.rotation.poll_once(h.bot)
        assert {call.chat_id for call in h.sent} == set(ADMINS)
        assert all(TEST_URL in call.text for call in h.sent)
        for call in h.sent:
            assert call.link_preview_options.is_disabled
            buttons = [b for row in call.reply_markup.inline_keyboard for b in row]
            assert next(b.copy_text.text for b in buttons if b.copy_text) == TEST_URL
            assert {b.text for b in buttons} >= {"Работает", "Не работает"}
        old_card = h.latest[789].message_id
        await h.callback(f"rotation:{action}:{OP_ID}", 789)
        getattr(h.core, f"{action}_rotation").assert_awaited_once_with(
            OP_ID, actor_telegram_id=789
        )
        assert h.op["stage"] == stage
        assert (789, old_card) in h.deleted
        assert TEST_URL not in h.sent[-1].model_dump_json(
            include={"text", "reply_markup"}
        )
        assert f"rotation:retry:{OP_ID}" not in callbacks(h.sent[-1].reply_markup)
        await h.callback(f"rotation:{action}:{OP_ID}", 123)
        assert getattr(h.core, f"{action}_rotation").await_count == 1
    finally:
        await h.close()


@pytest.mark.asyncio
async def test_rejected_retry_prepares_new_operation_needs_new_confirmation(
    monkeypatch,
):
    h = RotationHarness(monkeypatch)
    try:
        h.op = rotation("cleanup")
        await h.callback(f"rotation:retry:{OP_ID}")
        h.core.retry_rotation.assert_not_awaited()
        h.op = rotation("rejected", can_retry=False)
        await h.callback(f"rotation:retry:{OP_ID}")
        h.core.retry_rotation.assert_not_awaited()
        h.op = rotation("rejected")
        await h.callback(f"rotation:show:{OP_ID}")
        assert f"rotation:retry:{OP_ID}" in callbacks(h.sent[-1].reply_markup)
        await h.callback(f"rotation:retry:{OP_ID}", 456)
        h.core.retry_rotation.assert_awaited_once_with(OP_ID, actor_telegram_id=456)
        h.core.start_rotation.assert_not_awaited()
        assert f"rotation:start:{NEXT_ID}" in callbacks(h.sent[-1].reply_markup)
        assert "расходов нет" in h.sent[-1].text
        await h.callback(f"rotation:start:{NEXT_ID}", 789)
        h.core.start_rotation.assert_awaited_once_with(NEXT_ID, actor_telegram_id=789)
    finally:
        await h.close()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "stage", ["confirmation", "awaiting_test", "rejected", "complete"]
)
async def test_leave_as_is_cancels_only_pre_cutover_or_returns_menu(monkeypatch, stage):
    h = RotationHarness(monkeypatch)
    try:
        h.op = rotation(stage)
        await h.callback(f"rotation:leave:{OP_ID}")
        if stage in {"confirmation", "awaiting_test"}:
            h.core.cancel_rotation.assert_awaited_once_with(
                OP_ID, actor_telegram_id=123
            )
        else:
            h.core.cancel_rotation.assert_not_awaited()
            assert h.sent[-1].reply_markup.keyboard
        h.core.prepare_rotation.assert_not_awaited()
        h.core.start_rotation.assert_not_awaited()
        h.core.retry_rotation.assert_not_awaited()
    finally:
        await h.close()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "action,stage",
    [
        ("start", "queued"),
        ("approve", "confirmation"),
        ("approve", "cleanup"),
        ("reject", "migrating"),
        ("reject", "switched"),
        ("retry", "failed"),
        ("prepare", "provisioning"),
    ],
)
async def test_callbacks_require_expected_phase(monkeypatch, action, stage):
    h = RotationHarness(monkeypatch)
    try:
        h.op = rotation(stage)
        await h.callback(f"rotation:{action}:{OP_ID}")
        for name in ("start", "approve", "reject", "retry", "prepare", "cancel"):
            getattr(h.core, f"{name}_rotation").assert_not_awaited()
        assert "Не удалось" not in h.sent[-1].text
    finally:
        await h.close()


@pytest.mark.asyncio
async def test_permission_middleware_blocks_foreign_group_and_spoofed_callbacks(
    monkeypatch,
):
    h = RotationHarness(monkeypatch)
    try:
        h.op = rotation()
        await h.message(ROTATE_BUTTON, actor=999)
        await h.callback(f"rotation:start:{OP_ID}", actor=999)
        for chat_id, chat_type in [(-100, "group"), (456, "private")]:
            message = Message(
                message_id=10,
                date=datetime.now(UTC),
                chat=Chat(id=chat_id, type=chat_type),
                from_user=h.bot_user,
            )
            call = CallbackQuery(
                id="spoof",
                from_user=User(id=123, is_bot=False, first_name="Admin"),
                message=message,
                chat_instance="test",
                data=f"rotation:start:{OP_ID}",
            )
            await h.dispatcher.feed_update(
                h.bot, Update(update_id=100, callback_query=call)
            )
        h.core.current_rotation.assert_not_awaited()
        h.core.get_rotation.assert_not_awaited()
        h.core.start_rotation.assert_not_awaited()
        assert not h.sent
        assert all(
            call.show_alert for call in h.calls if isinstance(call, AnswerCallbackQuery)
        )
    finally:
        await h.close()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "data",
    [
        "rotation:start:../../admin",
        "rotation:start:https://evil.example",
        f"rotation:delete:{OP_ID}",
        f"rotation:start:{OP_ID}:extra",
        "rotation:start:bad",
    ],
)
async def test_invalid_callbacks_do_not_reach_api(monkeypatch, data):
    h = RotationHarness(monkeypatch)
    try:
        await h.callback(data)
        h.core.get_rotation.assert_not_awaited()
        h.core.start_rotation.assert_not_awaited()
        assert not h.sent
    finally:
        await h.close()


@pytest.mark.asyncio
async def test_timeout_result_is_re_read_without_duplicate_start(monkeypatch, caplog):
    h = RotationHarness(monkeypatch)
    try:
        h.op = rotation()

        async def uncertain(*args, **kwargs):
            h.op = rotation("queued")
            raise FamilyApiError()

        h.core.start_rotation.side_effect = uncertain
        await h.callback(f"rotation:start:{OP_ID}")
        assert "Результат действия мог сохраниться" in h.sent[-1].text
        assert f"rotation:show:{OP_ID}" in callbacks(h.sent[-1].reply_markup)
        await h.callback(f"rotation:start:{OP_ID}", 456)
        assert h.core.start_rotation.await_count == 1
        assert "в очереди" in h.sent[-1].text
        assert TEST_URL not in caplog.text
    finally:
        await h.close()


@pytest.mark.asyncio
async def test_conflict_reloads_winning_phase_without_reposting(monkeypatch):
    h = RotationHarness(monkeypatch)
    try:
        h.op = rotation("awaiting_test")

        async def conflict(*args, **kwargs):
            h.op = rotation("cleanup")
            raise FamilyApiError(409)

        h.core.approve_rotation.side_effect = conflict
        await h.callback(f"rotation:approve:{OP_ID}")
        assert h.core.get_rotation.await_count == 2
        assert h.core.approve_rotation.await_count == 1
        assert "очищает" in h.sent[-1].text
        assert TEST_URL not in h.sent[-1].text
    finally:
        await h.close()


@pytest.mark.asyncio
async def test_notification_persistence_url_readiness_and_safe_failures(
    monkeypatch,
    tmp_path,
    caplog,
):
    path = tmp_path / "ui.sqlite3"
    h = RotationHarness(monkeypatch, path)
    try:
        h.op = rotation("awaiting_test", test_subscription_url=None)
        await h.rotation.poll_once(h.bot)
        assert len(h.sent) == 3
        h.op = rotation("awaiting_test")
        await h.rotation.poll_once(h.bot)
        assert len(h.sent) == 6
        assert all(TEST_URL in c.text for c in h.sent[-3:])
        await h.rotation.poll_once(h.bot)
        assert len(h.sent) == 6
        h.ui.close()
        h.ui = ChatUI(path)
        h.reset_dispatcher()
        await h.rotation.poll_once(h.bot)
        assert len(h.sent) == 6
        h.op = rotation("complete", old_retirement_mode="manual")
        h.fail_send = True
        await h.rotation.poll_once(h.bot)
        assert all(
            not h.ui.rotation_notified(a, OP_ID, "complete", False) for a in ADMINS
        )
        h.fail_send = False
        await h.rotation.poll_once(h.bot)
        assert all(h.ui.rotation_notified(a, OP_ID, "complete", False) for a in ADMINS)
        assert all("вручную" in c.text for c in h.sent[-3:])
        rows = list(h.ui.db.execute("SELECT * FROM rotation_notifications"))
        assert TEST_URL not in repr(rows)
        assert TEST_URL.encode() not in path.read_bytes()
        assert TEST_URL not in caplog.text
        assert "test network failure" not in caplog.text
    finally:
        await h.close()


@pytest.mark.asyncio
async def test_poll_recovers_from_core_error_for_one_admin_without_leaking(
    monkeypatch, caplog
):
    h = RotationHarness(monkeypatch)
    try:
        h.core.current_rotation.side_effect = [
            FamilyApiError(503),
            rotation("awaiting_test"),
            rotation("awaiting_test"),
        ]
        await h.rotation.poll_once(h.bot)
        assert {c.chat_id for c in h.sent} == {456, 789}
        h.core.current_rotation.side_effect = None
        h.core.current_rotation.return_value = rotation("awaiting_test")
        await h.rotation.poll_once(h.bot)
        assert [c.chat_id for c in h.sent] == [456, 789, 123]
        assert TEST_URL not in caplog.text
    finally:
        await h.close()


@pytest.mark.parametrize(
    "stage",
    [
        "confirmation",
        "queued",
        "provisioning",
        "awaiting_test",
        "migrating",
        "switched",
        "waiting_retirement",
        "complete",
        "cleanup",
        "rejected",
        "cancelled",
        "rolling_back",
        "failed",
    ],
)
def test_stage_cards_only_publish_test_url_while_waiting(stage):
    item = operation(
        rotation(
            stage,
            test_subscription_url=TEST_URL,
            retirement_at="2026-12-01T12:00:00Z",
            failure_code="secret-must-not-render",
            detail="secret-must-not-render",
        )
    )
    text, markup = rotation_card(item)
    serialized = text + markup.model_dump_json()
    assert (TEST_URL in serialized) == (stage == "awaiting_test")
    assert "secret-must-not-render" not in serialized
    assert all(len(value.encode()) <= 64 for value in callbacks(markup))
    if stage == "waiting_retirement":
        assert "01.12.2026 12:00 UTC" in text
    if stage not in {
        "rejected",
        "confirmation",
        "awaiting_test",
        "complete",
        "cancelled",
    }:
        assert not any(
            ":retry:" in value or ":start:" in value for value in callbacks(markup)
        )


@pytest.mark.parametrize(
    "payload",
    [
        {"id": OP_ID, "status": "confirming"},
        {"id": OP_ID, "stage": "future-stage"},
        rotation("awaiting_test", test_subscription_url="file:///etc/secret"),
        rotation(
            "awaiting_test",
            test_subscription_url="https://user:secret@example.test/sub",
        ),
    ],
)
def test_invalid_operation_becomes_sanitized_api_error(payload):
    with pytest.raises(FamilyApiError, match="family API request failed"):
        operation(payload)


@pytest.mark.asyncio
async def test_telegram_error_with_secret_does_not_escape_rotation_card(
    monkeypatch, caplog
):
    h = RotationHarness(monkeypatch)
    try:
        h.op = rotation("awaiting_test")
        h.ui.notify = AsyncMock(
            side_effect=TelegramNetworkError(
                method=SendMessage(chat_id=123, text=TEST_URL),
                message=TEST_URL,
            )
        )
        await h.callback(f"rotation:show:{OP_ID}")
        assert not h.ui.rotation_notified(123, OP_ID, "awaiting_test", True)
        await h.rotation.poll_once(h.bot)
        assert TEST_URL not in caplog.text
    finally:
        await h.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("poll_fails", [False, True])
async def test_main_stops_notification_task_before_closing_resources(
    monkeypatch, poll_fails
):
    h = RotationHarness(monkeypatch)
    started = asyncio.Event()
    order = []

    async def poll(self, bot):
        started.set()
        try:
            if poll_fails:
                raise RuntimeError("poll failed")
            await asyncio.Future()
        finally:
            order.append("poll_stopped")

    async def dispatch(bot):
        await started.wait()

    close_ui = h.ui.close

    def close():
        order.append("ui_closed")
        close_ui()

    async def close_core():
        order.append("core_closed")

    async def close_bot():
        order.append("bot_closed")

    monkeypatch.setattr(main_module, "get_settings", lambda: h.settings)
    monkeypatch.setattr(main_module, "FamilyCoreClient", lambda *a, **kw: h.core)
    monkeypatch.setattr(main_module, "ChatUI", lambda *a: h.ui)
    monkeypatch.setattr(main_module, "Bot", lambda *a, **kw: h.bot)
    monkeypatch.setattr(
        main_module,
        "Dispatcher",
        lambda **kw: SimpleNamespace(
            include_router=lambda router: None,
            start_polling=dispatch,
        ),
    )
    monkeypatch.setattr(RotationUX, "poll", poll)
    monkeypatch.setattr(h.ui, "close", close)
    h.core.close = AsyncMock(side_effect=close_core)
    monkeypatch.setattr(h.bot.session, "close", close_bot)
    try:
        if poll_fails:
            with pytest.raises(RuntimeError, match="poll failed"):
                await main_module.main()
        else:
            await main_module.main()
        assert order == ["poll_stopped", "ui_closed", "core_closed", "bot_closed"]
    finally:
        close_ui()

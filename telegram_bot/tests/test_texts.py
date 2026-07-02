"""Unit-тесты функций texts.py."""
from datetime import datetime, timedelta, timezone

from app import texts
from app.backend_client import Subscription


def _make_sub(days_from_now: int = 30, status: str = "active") -> Subscription:
    now = datetime.now(tz=timezone.utc)
    return Subscription(
        id="x",
        user_id="y",
        status=status,
        started_at=now - timedelta(days=5),
        expires_at=now + timedelta(days=days_from_now),
    )


def test_welcome_contains_name():
    t = texts.welcome("Иван")
    assert "Иван" in t
    assert "BALAGAN VPN" in t


def test_welcome_no_name():
    t = texts.welcome(None)
    assert "друг" in t


def test_subscription_active_contains_days():
    sub = _make_sub(15)
    t = texts.subscription_active(sub)
    # expires_at = now+15d, but by the time texts.py recalculates now, might show 14
    assert "дн." in t
    assert "Действует до" in t


def test_subscription_active_no_expiry():
    sub = Subscription(
        id="x", user_id="y", status="active",
        started_at=datetime.now(tz=timezone.utc),
        expires_at=None,
    )
    t = texts.subscription_active(sub)
    assert "активна" in t


def test_subscription_inactive():
    t = texts.subscription_inactive()
    assert "нет" in t.lower()


def test_subscription_link_contains_url():
    t = texts.subscription_link("http://hub/sub/token123")
    assert "token123" in t


def test_reissue_warning_mentions_old_link():
    t = texts.reissue_warning()
    assert "перестанет работать" in t


def test_instructions_contains_platforms():
    t = texts.instructions()
    assert "iOS" in t
    assert "Android" in t
    assert "Windows" in t


def test_faq_contains_questions():
    t = texts.faq()
    assert "Безопасно" in t
    assert "Возврат" in t


def test_expiry_reminder_0_days():
    t = texts.expiry_reminder(0)
    assert "сегодня" in t.lower()


def test_expiry_reminder_3_days():
    t = texts.expiry_reminder(3)
    assert "3" in t


def test_admin_stats_contains_counts():
    t = texts.admin_stats(100, 42)
    assert "100" in t
    assert "42" in t


def test_admin_checksub_active():
    sub = _make_sub(10)
    t = texts.admin_checksub_active(123456, sub)
    assert "123456" in t
    assert "активна" in t


def test_admin_checksub_none():
    t = texts.admin_checksub_none(999)
    assert "999" in t


def test_payment_initiated():
    from app.backend_client import Plan
    plan = Plan(id="x", code="m1", display_name="1 месяц", duration_days=30, price_kopecks=20000, sort_order=1)
    t = texts.payment_initiated(plan, "https://pay.ru")
    assert "200" in t
    assert "1 месяц" in t


def test_choose_plan():
    t = texts.choose_plan()
    assert "тариф" in t.lower()


def test_error_texts_not_empty():
    assert texts.error_backend_unavailable()
    assert texts.error_generic()

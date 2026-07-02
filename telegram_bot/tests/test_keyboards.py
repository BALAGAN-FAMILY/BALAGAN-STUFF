"""Unit-тесты клавиатур."""
from app import keyboards
from app.backend_client import Plan


def _make_plan(code: str, price: int, order: int) -> Plan:
    return Plan(id="x", code=code, display_name=code, duration_days=30, price_kopecks=price * 100, sort_order=order)


def test_main_menu_kb_has_buttons():
    kb = keyboards.main_menu_kb()
    all_texts = [btn.text for row in kb.keyboard for btn in row]
    assert "💳 Оплата" in all_texts
    assert "🌐 Мой VPN" in all_texts
    assert "📱 Инструкция" in all_texts


def test_plans_kb_sorted_by_order():
    plans = [_make_plan("m12", 137, 3), _make_plan("m1", 200, 1), _make_plan("m3", 150, 2)]
    kb = keyboards.plans_kb(plans)
    buttons = [btn.text for row in kb.inline_keyboard for btn in row]
    plan_buttons = [b for b in buttons if "₽" in b]
    assert "m1" in plan_buttons[0]
    assert "m3" in plan_buttons[1]
    assert "m12" in plan_buttons[2]


def test_plans_kb_has_back_button():
    kb = keyboards.plans_kb([_make_plan("m1", 200, 1)])
    all_texts = [btn.text for row in kb.inline_keyboard for btn in row]
    assert any("Назад" in t for t in all_texts)


def test_plans_kb_callback_data():
    plans = [_make_plan("m1", 200, 1)]
    kb = keyboards.plans_kb(plans)
    data = [btn.callback_data for row in kb.inline_keyboard for btn in row if btn.callback_data]
    assert "buy:m1" in data


def test_subscription_kb_active_has_getlink():
    kb = keyboards.subscription_kb(has_active=True)
    data = [btn.callback_data for row in kb.inline_keyboard for btn in row if btn.callback_data]
    assert "sub:getlink" in data
    assert "sub:reissue" in data


def test_subscription_kb_inactive_has_buy():
    kb = keyboards.subscription_kb(has_active=False)
    data = [btn.callback_data for row in kb.inline_keyboard for btn in row if btn.callback_data]
    assert "menu:plans" in data


def test_payment_kb_has_url_button():
    kb = keyboards.payment_kb("https://pay.ru", "m1")
    urls = [btn.url for row in kb.inline_keyboard for btn in row if btn.url]
    assert "https://pay.ru" in urls


def test_confirm_reissue_kb_has_confirm_and_cancel():
    kb = keyboards.confirm_reissue_kb()
    data = [btn.callback_data for row in kb.inline_keyboard for btn in row if btn.callback_data]
    assert "sub:reissue_confirm" in data
    assert "sub:getlink" in data


def test_back_to_menu_kb():
    kb = keyboards.back_to_menu_kb()
    data = [btn.callback_data for row in kb.inline_keyboard for btn in row if btn.callback_data]
    assert "menu:main" in data

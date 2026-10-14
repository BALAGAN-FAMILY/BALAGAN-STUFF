from datetime import UTC, datetime, timedelta

from balagan_bot.billing_client import Plan
from balagan_bot.handlers import _admin, _date
from balagan_bot.keyboards import (
    admin_customer,
    admin_panel,
    apps,
    main_menu,
    partner_details,
    payment,
    plan_buttons,
    subscription_button,
    subscription_detail,
    subscriptions,
    tier_buttons,
)
from balagan_bot.keyboards import test_payment as payment_test_keyboard
from balagan_bot.texts import (
    INSTRUCTIONS,
    PRE_START_DESCRIPTION,
    active_subscription_url,
    choose_duration,
    choose_plan,
    discount_promo_create_prompt,
    discount_promo_edit_prompt,
    discount_promo_item,
    partner_admin_help,
    partner_admin_list,
    partner_stats,
    public_payment_notice,
    subscriptions_list,
)
from balagan_bot.texts import main_menu as main_menu_text
from balagan_bot.texts import payment as payment_text
from balagan_bot.texts import subscription_detail as subscription_detail_text


def test_tariff_buttons_use_billing_prices() -> None:
    plans = [
        Plan(
            f"{prefix}_d{devices}_m{months}",
            "Тариф",
            months * 30,
            100,
            tier,
            device_limit=devices,
        )
        for prefix, tier in (("std", "standard"), ("reg", "regions"))
        for months in (1, 3, 6)
        for devices in (2, 5, 10)
    ]
    first_step = tier_buttons()
    assert [row[0].text for row in first_step.inline_keyboard] == [
        "⚡ Обычный VPN",
        "🛡 Для регионов",
        "« Главное меню",
    ]
    assert [row[0].callback_data for row in first_step.inline_keyboard[:2]] == [
        "tier:standard",
        "tier:regions",
    ]
    standard = plan_buttons(plans, access_tier="standard")
    regions = plan_buttons(plans, access_tier="regions")
    for keyboard in (standard, regions):
        assert [
            [button.text for button in row] for row in keyboard.inline_keyboard[:3]
        ] == [
            [f"{months} м | {devices} уст." for devices in (2, 5, 10)]
            for months in (1, 3, 6)
        ]
        assert keyboard.inline_keyboard[-1][0].text == "« Выбор тарифа"

    discounted = plan_buttons(
        [
            Plan(
                "reg_d5_m1",
                "Регионы · 1 месяц",
                30,
                300,
                "regions",
                discounted_price_rubles=240,
                discount_percent=20,
            )
        ],
        access_tier="regions",
    )
    assert discounted.inline_keyboard[0][0].text == "1 м | 5 уст."


def test_public_tariff_ui_does_not_expose_transport_name() -> None:
    regions = Plan("reg_m1", "Регионы · 1 месяц", 30, 300, "regions")
    rendered = "\n".join(
        [
            choose_plan(),
            choose_duration("standard"),
            choose_duration("regions"),
            payment_text(regions),
        ]
    )
    assert "cdn" not in rendered.casefold()


def test_subscription_is_copy_button_not_public_url_button() -> None:
    keyboard = subscription_button("https://core.example/subscriptions/secret")
    button = keyboard.inline_keyboard[0][0]
    assert button.copy_text is not None
    assert button.url is None


def test_subscription_card_shows_registered_devices_and_unknown_core_state() -> None:
    item = {
        "subscription_id": 42,
        "status": "active",
        "plan_code": "reg_d5_m1",
        "device_limit": 5,
        "device_count": 3,
        "subscription_url": "https://example.test/subscription/token",
        "expires_at": "2027-01-01T00:00:00+00:00",
    }
    assert "Устройств: <b>3/5</b>" in subscription_detail_text(item)
    assert "Устройств: <b>—/5</b>" in subscription_detail_text(
        {**item, "device_count": None}
    )
    buttons = [
        button for row in subscription_detail(item).inline_keyboard for button in row
    ]
    assert [button.text for button in buttons[:3]] == [
        "📋 Скопировать подписку",
        "🔄 Продлить подписку",
        "♻️ Сбросить количество устройств",
    ]
    assert buttons[2].callback_data == "resetdev:42"
    expired = subscription_detail({**item, "status": "expired"})
    assert not any(
        button.callback_data == "resetdev:42"
        for row in expired.inline_keyboard
        for button in row
    )


def test_main_menu_and_expiry_format() -> None:
    labels = [button.text for row in main_menu().inline_keyboard for button in row]
    assert "💳 Оплата" in labels
    assert "🌐 Мой VPN" not in labels
    assert "📱 Инструкция" in labels
    assert "❔ FAQ" not in labels
    expiry = datetime(2026, 12, 1, tzinfo=UTC).isoformat()
    assert _date(expiry) == "01.12.2026"


def test_admin_menu_is_only_added_for_admin_keyboard() -> None:
    public_labels = [
        button.text for row in main_menu().inline_keyboard for button in row
    ]
    admin_labels = [
        button.text
        for row in main_menu(is_admin=True).inline_keyboard
        for button in row
    ]
    assert "🛠 Админ" not in public_labels
    assert "🛠 Админ" in admin_labels
    actions = {
        button.callback_data for row in admin_panel().inline_keyboard for button in row
    }
    assert actions == {
        "admin:stats",
        "admin:search",
        "admin:grant",
        "admin:suspend",
        "admin:partners",
        "admin:discounts",
        "admin:refresh:admins",
        "admin:refresh:all",
        "admin:overages",
        "admin:reissue",
        "goto:main",
    }


def test_permanent_discount_promo_is_explained_and_rendered() -> None:
    promo = {
        "code": "FOREVER",
        "discount_percent": 20,
        "duration_hours": 0,
        "valid_until": None,
        "redemption_count": 0,
        "max_redemptions": 100,
        "is_active": True,
    }

    rendered = discount_promo_item(promo)

    assert "Срок: <b>бессрочно</b>" in rendered
    assert "Действует до: <b>бессрочно</b>" in rendered
    assert "<code>0</code> часов — бессрочно" in discount_promo_create_prompt()
    assert "0 — бессрочно" in discount_promo_edit_prompt(promo, "duration_hours")


def test_partner_ui_is_referral_counter_only() -> None:
    rendered = partner_stats(
        {
            "ref_code": "partner",
            "promo_code": "PARTNER",
            "referred_users": 7,
            "first_purchase_total_rubles": 12_340,
        },
        "balagan_vpn_bot",
    )
    assert "Приведено пользователей: <b>7</b>" in rendered
    assert "Комис" not in rendered
    assert "Баланс" not in rendered
    assert "Платеж" not in rendered
    assert "Сумма первых покупок: <b>12 340 ₽</b>" in rendered
    keyboard = partner_details("partner", "PARTNER", "balagan_vpn_bot")
    copy_link = keyboard.inline_keyboard[0][0]
    copy_promo = keyboard.inline_keyboard[1][0]
    assert copy_link.copy_text.text == (
        "https://t.me/balagan_vpn_bot?start=ref_partner"
    )
    assert copy_promo.copy_text.text == "PARTNER"

    without_promo = partner_details("partner", None, "balagan_vpn_bot")
    assert [row[0].text for row in without_promo.inline_keyboard] == [
        "📋 Скопировать ссылку",
        "« Главное меню",
    ]

    admin_rendered = partner_admin_list(
        [
            {
                "name": "Партнёр",
                "ref_code": "partner",
                "promo_code": "PARTNER",
                "is_active": True,
                "referred_users": 7,
                "first_purchase_total_rubles": 12_340,
            }
        ]
    )
    assert "Промокод: <code>PARTNER</code>" in admin_rendered
    assert "Сумма первых покупок: <b>12 340 ₽</b>" in admin_rendered
    help_text = partner_admin_help()
    assert "ПРОЦЕНТ" not in help_text
    assert "partner_payout" not in help_text


def test_pre_start_description_lists_features_without_intro_or_link() -> None:
    assert PRE_START_DESCRIPTION == (
        "👋 Добро пожаловать в BALAGAN VPN\n\n"
        "🌐 Подключить VPN\n"
        "📱 Получить инструкцию для своего устройства\n"
        "📅 Управлять подпиской\n"
        "💬 Связаться с поддержкой"
    )
    assert "Здесь вы можете" not in PRE_START_DESCRIPTION
    assert "@" not in PRE_START_DESCRIPTION


def test_instructions_cover_purchase_import_and_mobile_profile() -> None:
    assert "1. В разделе «💳 Оплата»" in INSTRUCTIONS
    assert "Happ или Anywhere" in INSTRUCTIONS
    assert "вставьте ссылку из буфера обмена" in INSTRUCTIONS
    assert "профиль «Белые списки»" in INSTRUCTIONS
    assert "Мой VPN" not in INSTRUCTIONS
    assert "Hiddify" not in INSTRUCTIONS


def test_test_payment_uses_private_callback_instead_of_public_url() -> None:
    keyboard = payment_test_keyboard("00000000-0000-4000-8000-000000000001")
    button = keyboard.inline_keyboard[0][0]
    assert button.callback_data == "testpay:00000000-0000-4000-8000-000000000001"
    assert button.url is None
    assert "только администратору" in public_payment_notice()


def test_live_payment_has_external_checkout_and_status_check() -> None:
    keyboard = payment(
        "00000000-0000-4000-8000-000000000001",
        "https://yookassa.example/checkout/1",
        "regions",
    )
    assert keyboard.inline_keyboard[0][0].url == ("https://yookassa.example/checkout/1")
    assert keyboard.inline_keyboard[1][0].callback_data == (
        "paycheck:00000000-0000-4000-8000-000000000001"
    )
    assert keyboard.inline_keyboard[2][0].callback_data == "tier:regions"


def test_inline_keyboards_contain_only_unique_actions() -> None:
    app_labels = [button.text for row in apps().inline_keyboard for button in row]
    assert app_labels == [
        "Happ · все платформы",
        "Anywhere · iPhone / Mac",
        "« Главное меню",
    ]
    instruction = apps("https://core.example/subscriptions/secret")
    assert instruction.inline_keyboard[0][0].copy_text is not None
    assert instruction.inline_keyboard[0][0].url is None


def test_admin_customer_can_copy_private_subscription() -> None:
    keyboard = admin_customer(123456789, "https://core.example/subscriptions/secret")
    button = keyboard.inline_keyboard[0][0]
    assert button.text == "📋 Скопировать подписку пользователя"
    assert button.copy_text is not None
    callbacks = [
        item.callback_data
        for row in keyboard.inline_keyboard
        for item in row
        if item.callback_data
    ]
    assert "admin:renew_to:123456789" in callbacks


def test_active_main_menu_contains_copy_and_renewal_buttons() -> None:
    keyboard = main_menu(
        subscription_url="https://core.example/subscriptions/secret",
        renewal_tier="regions",
    )
    copy_button, renewal_button = keyboard.inline_keyboard[0]
    assert copy_button.text == "📋 Скопировать подписку"
    assert copy_button.copy_text is not None
    assert renewal_button.text == "🔄 Продлить подписку"
    assert renewal_button.callback_data == "goto:subscriptions"

    renewal_terms = plan_buttons(
        [Plan("reg_m1", "Регионы · 1 месяц", 30, 300, "regions")],
        access_tier="regions",
        back_to_subscriptions=True,
    )
    back = renewal_terms.inline_keyboard[-1][0]
    assert back.text == "« К подпискам"
    assert back.callback_data == "goto:subscriptions"


def test_multiple_subscriptions_move_copy_buttons_to_subscriptions_page() -> None:
    customer = {
        "subscription_url": "https://core.example/subscriptions/secret",
        "subscription_count": 2,
        "entitlement_status": "active",
        "entitlement_expires_at": (datetime.now(UTC) + timedelta(days=30)).isoformat(),
    }
    assert active_subscription_url(customer) is None
    items = [
        {
            "subscription_id": 1,
            "subscription_url": "https://core.example/subscriptions/one",
            "status": "active",
            "plan_code": "std_m3",
            "expires_at": "2026-12-01T00:00:00+00:00",
        },
        {
            "subscription_id": 2,
            "subscription_url": "https://core.example/subscriptions/two",
            "status": "active",
            "plan_code": "reg_m12",
            "expires_at": "2027-01-01T00:00:00+00:00",
        },
    ]
    keyboard = subscriptions(items)
    assert [[button.text for button in row] for row in keyboard.inline_keyboard] == [
        ["📄 Подписка 1"],
        ["📄 Подписка 2"],
        ["« Главное меню"],
    ]
    assert keyboard.inline_keyboard[0][0].callback_data == "sub:1"
    assert keyboard.inline_keyboard[1][0].callback_data == "sub:2"
    rendered = subscriptions_list(items)
    assert "Источник" not in rendered
    assert "plan_code" not in rendered
    assert "Подписка 1" in rendered
    assert "Тариф: <b>Обычный 3 мес</b>" in rendered
    assert "Тариф: <b>Регионы 12 мес</b>" in rendered
    assert "Выберите подписку" in rendered


def test_suspended_or_expired_customer_has_no_copy_button() -> None:
    future = (datetime.now(UTC) + timedelta(days=30)).isoformat()
    active = {
        "subscription_url": "https://core.example/subscriptions/secret",
        "entitlement_status": "active",
        "entitlement_expires_at": future,
    }
    suspended = {**active, "entitlement_status": "suspended"}
    expired = {**active, "entitlement_expires_at": "2020-01-01T00:00:00+00:00"}
    assert active_subscription_url(active) == active["subscription_url"]
    assert active_subscription_url(suspended) is None
    assert active_subscription_url(expired) is None
    assert "⌛ Срок подписки истёк" in main_menu_text(expired)

    expired_items = [
        {
            "subscription_id": 1,
            "subscription_url": "https://core.example/subscriptions/expired",
            "status": "active",
            "plan_code": "reg_m1",
            "expires_at": "2020-01-01T00:00:00+00:00",
        }
    ]
    assert "⌛ истекла" in subscriptions_list(expired_items)
    expired_keyboard = subscriptions([{**expired_items[0], "status": "expired"}])
    assert [button.text for button in expired_keyboard.inline_keyboard[0]] == [
        "📄 Подписка 1"
    ]


def test_suspended_subscription_remains_visible_with_stopped_status() -> None:
    suspended = {
        "subscription_url": "https://core.example/subscriptions/secret",
        "entitlement_status": "suspended",
        "entitlement_expires_at": "2026-12-01T00:00:00+00:00",
    }
    rendered = main_menu_text(suspended)
    assert "⛔ VPN остановлен администратором" in rendered
    assert "01.12.2026" not in rendered
    assert "Срок подписки" not in rendered
    assert "Подписок пока нет" in subscriptions_list([])
    assert active_subscription_url(suspended) is None


def test_only_configured_admin_can_open_test_checkout() -> None:
    assert _admin({"is_admin": True}) is True
    assert _admin({"is_admin": False}) is False
    assert _admin(None) is False

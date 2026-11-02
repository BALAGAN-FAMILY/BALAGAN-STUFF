from __future__ import annotations

from aiogram.types import (
    CopyTextButton,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
)

from .billing_client import Plan

_HAPP_URL = "https://happ.info/"
_ANYWHERE_URL = "https://apps.apple.com/app/anywhere-vless-proxy/id6758235178"


def main_menu(
    *,
    is_admin: bool = False,
    subscription_url: str | None = None,
    renewal_tier: str | None = None,
    renewal_subscription_id: int | None = None,
) -> InlineKeyboardMarkup:
    rows: list[list[InlineKeyboardButton]] = []
    if subscription_url:
        rows.append(
            [
                InlineKeyboardButton(
                    text="📋 Скопировать подписку",
                    copy_text=CopyTextButton(text=subscription_url),
                ),
                InlineKeyboardButton(
                    text="🔄 Продлить подписку",
                    callback_data=_renewal_callback(
                        renewal_tier, renewal_subscription_id
                    ),
                ),
            ]
        )
    rows.extend(
        [
            [
                InlineKeyboardButton(
                    text="📋 Подписки", callback_data="goto:subscriptions"
                ),
            ],
            [
                InlineKeyboardButton(text="💳 Оплата", callback_data="goto:buy"),
                InlineKeyboardButton(text="📱 Инструкция", callback_data="goto:help"),
            ],
            [
                InlineKeyboardButton(text="💬 Поддержка", callback_data="goto:support"),
            ],
        ]
    )
    if is_admin:
        rows.append([InlineKeyboardButton(text="🛠 Админ", callback_data="admin:menu")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def main_only() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="« Главное меню", callback_data="goto:main")]
        ]
    )


def partner_details(
    ref_code: str, promo_code: str | None, bot_username: str
) -> InlineKeyboardMarkup:
    link = f"https://t.me/{bot_username}?start=ref_{ref_code}"
    rows = [
        [
            InlineKeyboardButton(
                text="📋 Скопировать ссылку",
                copy_text=CopyTextButton(text=link),
            )
        ]
    ]
    if promo_code:
        rows.append(
            [
                InlineKeyboardButton(
                    text="📋 Скопировать промокод",
                    copy_text=CopyTextButton(text=promo_code),
                )
            ]
        )
    rows.append(
        [InlineKeyboardButton(text="« Главное меню", callback_data="goto:main")]
    )
    return InlineKeyboardMarkup(inline_keyboard=rows)


def subscriptions(items: list[dict]) -> InlineKeyboardMarkup:
    rows: list[list[InlineKeyboardButton]] = []
    for index, item in enumerate(items, start=1):
        row: list[InlineKeyboardButton] = []
        url = item.get("subscription_url")
        if url and item.get("status") == "active":
            row.append(
                InlineKeyboardButton(
                    text=f"📋 Скопировать подписку {index}",
                    copy_text=CopyTextButton(text=url),
                )
            )
        row.append(
            InlineKeyboardButton(
                text=f"🔄 Продлить подписку {index}",
                callback_data=_renewal_callback(
                    item.get("plan_code"), item.get("subscription_id")
                ),
            )
        )
        rows.append(row)
    rows.append(
        [InlineKeyboardButton(text="« Главное меню", callback_data="goto:main")]
    )
    return InlineKeyboardMarkup(inline_keyboard=rows)


def _renewal_callback(
    plan_or_tier: str | None, subscription_id: int | None = None
) -> str:
    if subscription_id is None:
        return "goto:subscriptions"
    if plan_or_tier in {"standard", "regions"}:
        return f"renew:{subscription_id}:{plan_or_tier}"
    if isinstance(plan_or_tier, str):
        if plan_or_tier.startswith("std_"):
            return f"renew:{subscription_id}:standard"
        if plan_or_tier.startswith("reg_"):
            return f"renew:{subscription_id}:regions"
    return "goto:subscriptions"


def admin_panel() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text="📊 Сводка", callback_data="admin:stats"),
                InlineKeyboardButton(
                    text="🔎 Найти пользователя", callback_data="admin:search"
                ),
            ],
            [
                InlineKeyboardButton(
                    text="🤝 Партнёры", callback_data="admin:partners"
                ),
                InlineKeyboardButton(text="🏷 Скидки", callback_data="admin:discounts"),
            ],
            [
                InlineKeyboardButton(
                    text="🎫 Выдать подписку", callback_data="admin:grant"
                ),
                InlineKeyboardButton(
                    text="⛔ Остановить доступ", callback_data="admin:suspend"
                ),
            ],
            [
                InlineKeyboardButton(
                    text="🔄 Refresh подписок у админов",
                    callback_data="admin:refresh:admins",
                )
            ],
            [
                InlineKeyboardButton(
                    text="🔄 Refresh подписок у всех пользователей",
                    callback_data="admin:refresh:all",
                )
            ],
            [InlineKeyboardButton(text="« Главное меню", callback_data="goto:main")],
        ]
    )


def admin_refresh_confirmation(scope: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="✅ Запустить refresh",
                    callback_data=f"admin:refresh_confirm:{scope}",
                )
            ],
            [InlineKeyboardButton(text="« Админ-панель", callback_data="admin:menu")],
        ]
    )


def admin_refresh_status(job_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="🔎 Проверить ход обновления",
                    callback_data=f"admin:refresh_status:{job_id}",
                )
            ],
            [InlineKeyboardButton(text="« Админ-панель", callback_data="admin:menu")],
        ]
    )


def admin_discount_promos(items: list[dict]) -> InlineKeyboardMarkup:
    rows = [
        [
            InlineKeyboardButton(
                text=(
                    f"{'✅' if item.get('is_active') else '⛔'} "
                    f"{item['code']} · {item['discount_percent']}%"
                ),
                callback_data=f"admin:dp:{item['promo_id']}",
            )
        ]
        for item in items[:20]
    ]
    rows.extend(
        [
            [InlineKeyboardButton(text="➕ Создать", callback_data="admin:dpc")],
            [InlineKeyboardButton(text="🛠 Админ-панель", callback_data="admin:menu")],
        ]
    )
    return InlineKeyboardMarkup(inline_keyboard=rows)


def admin_discount_promo(promo: dict) -> InlineKeyboardMarkup:
    promo_id = promo["promo_id"]
    toggle = "⛔ Отключить" if promo.get("is_active") else "✅ Включить"
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="✏️ Скидка %",
                    callback_data=f"admin:dpe:{promo_id}:discount_percent",
                ),
                InlineKeyboardButton(
                    text="⏱ Срок, ч",
                    callback_data=f"admin:dpe:{promo_id}:duration_hours",
                ),
            ],
            [
                InlineKeyboardButton(
                    text="🔢 Лимит",
                    callback_data=f"admin:dpe:{promo_id}:max_redemptions",
                ),
                InlineKeyboardButton(
                    text=toggle, callback_data=f"admin:dpt:{promo_id}"
                ),
            ],
            [
                InlineKeyboardButton(
                    text="« К промокодам",
                    callback_data="admin:discounts",
                )
            ],
        ]
    )


def admin_discount_cancel(promo_id: int | None = None) -> InlineKeyboardMarkup:
    callback = f"admin:dp:{promo_id}" if promo_id is not None else "admin:discounts"
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="« Отмена", callback_data=callback)]
        ]
    )


def admin_customer(
    telegram_id: int, subscription_url: str | None = None
) -> InlineKeyboardMarkup:
    rows: list[list[InlineKeyboardButton]] = []
    if subscription_url:
        rows.append(
            [
                InlineKeyboardButton(
                    text="📋 Скопировать подписку пользователя",
                    copy_text=CopyTextButton(text=subscription_url),
                )
            ]
        )
    rows.extend(
        [
            [
                InlineKeyboardButton(
                    text="🎫 Выдать подписку",
                    callback_data=f"admin:grant_to:{telegram_id}",
                ),
                InlineKeyboardButton(
                    text="🔄 Продлить",
                    callback_data=f"admin:renew_to:{telegram_id}",
                ),
            ],
            [
                InlineKeyboardButton(
                    text="⛔ Остановить доступ",
                    callback_data=f"admin:suspend_confirm:{telegram_id}",
                ),
            ],
            [InlineKeyboardButton(text="🛠 Админ-панель", callback_data="admin:menu")],
        ]
    )
    return InlineKeyboardMarkup(inline_keyboard=rows)


def admin_plans(
    telegram_id: int, plans: list[Plan], grant_token: str
) -> InlineKeyboardMarkup:
    rows = [
        [
            InlineKeyboardButton(
                text=f"{plan.display_name} · {plan.price_rubles} ₽",
                callback_data=(
                    f"admin:grant_plan:{telegram_id}:{plan.code}:{grant_token}"
                ),
            )
        ]
        for plan in sorted(plans, key=lambda item: item.duration_days)
    ]
    rows.append(
        [InlineKeyboardButton(text="🛠 Админ-панель", callback_data="admin:menu")]
    )
    return InlineKeyboardMarkup(inline_keyboard=rows)


def admin_renew_subscriptions(
    telegram_id: int, subscriptions: list[dict]
) -> InlineKeyboardMarkup:
    rows: list[list[InlineKeyboardButton]] = []
    for item in subscriptions:
        plan_code = str(item.get("plan_code") or "")
        tier = "regions" if plan_code.startswith("reg_") else "standard"
        expiry = str(item.get("expires_at") or "—")[:10]
        rows.append(
            [
                InlineKeyboardButton(
                    text=f"#{item['subscription_id']} · {plan_code} · до {expiry}",
                    callback_data=(
                        f"admin:renew_sub:{telegram_id}:"
                        f"{item['subscription_id']}:{tier}"
                    ),
                )
            ]
        )
    rows.append(
        [InlineKeyboardButton(text="🛠 Админ-панель", callback_data="admin:menu")]
    )
    return InlineKeyboardMarkup(inline_keyboard=rows)


def admin_renew_plans(
    telegram_id: int,
    subscription_id: int,
    access_tier: str,
    plans: list[Plan],
    token: str,
) -> InlineKeyboardMarkup:
    rows = [
        [
            InlineKeyboardButton(
                text=f"{plan.display_name} · {plan.price_rubles} ₽",
                callback_data=(
                    f"admin:renew_plan:{telegram_id}:{subscription_id}:"
                    f"{plan.code}:{token}"
                ),
            )
        ]
        for plan in sorted(plans, key=lambda item: item.duration_days)
        if plan.access_tier == access_tier
    ]
    rows.append(
        [InlineKeyboardButton(text="🛠 Админ-панель", callback_data="admin:menu")]
    )
    return InlineKeyboardMarkup(inline_keyboard=rows)


def admin_grant_status(order_id: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="🔄 Проверить выполнение",
                    callback_data=f"admin:order:{order_id}",
                )
            ],
            [InlineKeyboardButton(text="🛠 Админ-панель", callback_data="admin:menu")],
        ]
    )


def admin_suspend_confirmation(telegram_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="⛔ Подтвердить остановку",
                    callback_data=f"admin:suspend_do:{telegram_id}",
                )
            ],
            [InlineKeyboardButton(text="🛠 Отмена", callback_data="admin:menu")],
        ]
    )


def tier_buttons() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="⚡ Обычный VPN",
                    callback_data="tier:standard",
                )
            ],
            [
                InlineKeyboardButton(
                    text="🛡 Без границ",
                    callback_data="tier:regions",
                )
            ],
            [InlineKeyboardButton(text="« Главное меню", callback_data="goto:main")],
        ]
    )


def plan_buttons(
    plans: list[Plan],
    *,
    access_tier: str,
    back_to_subscriptions: bool = False,
    subscription_id: int | None = None,
) -> InlineKeyboardMarkup:
    ordered = sorted(
        (plan for plan in plans if plan.access_tier == access_tier),
        key=lambda item: item.duration_days,
    )
    rows: list[list[InlineKeyboardButton]] = []
    for plan in ordered:
        promo_price = plan.discounted_price_rubles
        if promo_price is not None and promo_price < plan.price_rubles:
            price = f"{plan.price_rubles} ₽ → {promo_price} ₽"
            suffix = f" · промо −{plan.discount_percent}%"
        else:
            price = f"{plan.price_rubles} ₽"
            duration_discount = _discount(plan, ordered)
            suffix = f" · −{duration_discount}%" if duration_discount else ""
        rows.append(
            [
                InlineKeyboardButton(
                    text=f"{_duration_label(plan.duration_days)} · {price}{suffix}",
                    callback_data=(
                        f"renewbuy:{subscription_id}:{plan.code}"
                        if subscription_id is not None
                        else f"buy:{plan.code}"
                    ),
                )
            ]
        )
    promo_target = str(subscription_id) if subscription_id is not None else "new"
    rows.append(
        [
            InlineKeyboardButton(
                text="🏷 Ввести промокод",
                callback_data=f"promo:enter:{access_tier}:{promo_target}",
            )
        ]
    )
    if back_to_subscriptions:
        rows.append(
            [
                InlineKeyboardButton(
                    text="« К подпискам", callback_data="goto:subscriptions"
                )
            ]
        )
    else:
        rows.append(
            [InlineKeyboardButton(text="« Выбор тарифа", callback_data="goto:buy")]
        )
    return InlineKeyboardMarkup(inline_keyboard=rows)


def promo_entry_cancel(
    access_tier: str, subscription_id: int | None = None
) -> InlineKeyboardMarkup:
    callback = (
        _renewal_callback(access_tier, subscription_id)
        if subscription_id is not None
        else f"tier:{access_tier}"
    )
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="« Назад к срокам", callback_data=callback)]
        ]
    )


def confirm_new_subscription(plan_code: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="Создать новую подписку", callback_data=f"newbuy:{plan_code}"
                )
            ],
            [
                InlineKeyboardButton(
                    text="Продлить существующую", callback_data="goto:subscriptions"
                )
            ],
        ]
    )


def test_payment(order_id: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="🧪 Провести тестовую оплату",
                    callback_data=f"testpay:{order_id}",
                )
            ],
            [InlineKeyboardButton(text="« Главное меню", callback_data="goto:main")],
        ]
    )


def payment(
    order_id: str,
    checkout_url: str,
    access_tier: str | None = None,
    *,
    subscription_id: int | None = None,
) -> InlineKeyboardMarkup:
    back_callback = f"tier:{access_tier}" if access_tier else "goto:buy"
    if subscription_id is not None:
        back_callback = _renewal_callback(access_tier, subscription_id)
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="💳 Перейти к оплате",
                    url=checkout_url,
                )
            ],
            [
                InlineKeyboardButton(
                    text="🔄 Проверить оплату",
                    callback_data=f"paycheck:{order_id}",
                )
            ],
            [InlineKeyboardButton(text="« Тарифы", callback_data=back_callback)],
        ]
    )


def subscription_button(url: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="📋 Скопировать подписку",
                    copy_text=CopyTextButton(text=url),
                )
            ],
            [InlineKeyboardButton(text="Главное меню", callback_data="goto:main")],
        ]
    )


def apps(subscription_url: str | None = None) -> InlineKeyboardMarkup:
    rows: list[list[InlineKeyboardButton]] = []
    if subscription_url:
        rows.append(
            [
                InlineKeyboardButton(
                    text="📋 Скопировать подписку",
                    copy_text=CopyTextButton(text=subscription_url),
                )
            ]
        )
    rows.extend(
        [
            [InlineKeyboardButton(text="Happ · все платформы", url=_HAPP_URL)],
            [InlineKeyboardButton(text="Anywhere · iPhone / Mac", url=_ANYWHERE_URL)],
            [InlineKeyboardButton(text="« Главное меню", callback_data="goto:main")],
        ]
    )
    return InlineKeyboardMarkup(inline_keyboard=rows)


def _duration_label(duration_days: int) -> str:
    return {
        30: "1 месяц",
        90: "3 месяца",
        180: "6 месяцев",
        365: "12 месяцев",
    }.get(duration_days, f"{duration_days} дней")


def _discount(plan: Plan, plans: list[Plan]) -> int:
    base = next(
        (
            item
            for item in plans
            if item.access_tier == plan.access_tier and item.duration_days == 30
        ),
        None,
    )
    if base is None or base.code == plan.code:
        return 0
    months = {30: 1, 90: 3, 180: 6, 365: 12}.get(plan.duration_days)
    if months is None:
        months = max(1, round(plan.duration_days / 30))
    full_price = base.price_rubles * months
    discount_numerator = max(0, full_price - plan.price_rubles) * 100
    return (discount_numerator + full_price - 1) // full_price

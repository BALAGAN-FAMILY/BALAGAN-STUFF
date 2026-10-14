from __future__ import annotations

import html
import re
from datetime import datetime

from .billing_client import Plan

WELCOME = (
    "👋 <b>Добро пожаловать в BALAGAN VPN</b>\n\n"
    "🌐 Подключить VPN\n"
    "📱 Получить инструкцию для своего устройства\n"
    "📅 Управлять подпиской\n"
    "💬 Связаться с поддержкой"
)

PRE_START_DESCRIPTION = (
    "👋 Добро пожаловать в BALAGAN VPN\n\n"
    "🌐 Подключить VPN\n"
    "📱 Получить инструкцию для своего устройства\n"
    "📅 Управлять подпиской\n"
    "💬 Связаться с поддержкой"
)

INSTRUCTIONS = (
    "<b>Как подключиться</b>\n\n"
    "1. В разделе «💳 Оплата» выберите тариф и оплатите подписку.\n"
    "2. Установите Happ или Anywhere.\n"
    "3. Нажмите «📋 Скопировать подписку» ниже.\n"
    "4. Откройте приложение, нажмите «+» и вставьте ссылку из буфера обмена.\n"
    "5. Выберите подключение и включите VPN.\n\n"
    "Если у вас тариф «Для регионов», на мобильном интернете выбирайте "
    "профиль «Белые списки».\n\n"
    "Если новые подключения не появились — обновите подписку в приложении."
)

FAQ = (
    "❔ <b>Частые вопросы</b>\n\n"
    "<b>Какие устройства поддерживаются?</b>\n"
    "📱 iPhone и Android\n"
    "💻 Windows, macOS и Linux\n\n"
    "<b>Какие подключения входят в подписку?</b>\n"
    "Несколько вариантов подключения. Приложение выберет доступный вариант.\n\n"
    "<b>Где проходит VPN-трафик?</b>\n"
    "Напрямую между вашим устройством и VPN-сервером.\n\n"
    "<b>Платежи уже работают?</b>\n"
    "Да. Оплата проходит на защищённой странице ЮKassa, после чего бот "
    "автоматически создаёт или продлевает доступ.\n\n"
    "<b>Не получается подключиться?</b>\n"
    "Откройте раздел «💬 Поддержка» — поможем с настройкой."
)


def main_menu(customer: dict | None) -> str:
    lines = ["<b>Главное меню</b>", ""]
    if _active(customer):
        lines.extend(["✅ VPN активен", f"Доступ до: <b>{_expiry(customer)}</b>"])
    elif _expired(customer):
        lines.extend(
            ["⌛ Срок подписки истёк", f"Доступ был до: <b>{_expiry(customer)}</b>"]
        )
    elif customer and customer.get("entitlement_status") == "suspended":
        lines.append("⛔ VPN остановлен администратором")
    else:
        lines.append("Подписка пока не оформлена")
    lines.extend(["", "Выберите действие ниже."])
    return "\n".join(lines)


def subscriptions_list(items: list[dict]) -> str:
    if not items:
        return "<b>Мои подписки</b>\n\nПодписок пока нет."
    lines = ["<b>Мои подписки</b>", ""]
    for index, item in enumerate(items, start=1):
        raw_status = item.get("status")
        if raw_status == "active" and _date_expired(item.get("expires_at")):
            raw_status = "expired"
        status = {
            "active": "✅ активна",
            "pending": "⏳ оформляется",
            "suspended": "⛔ остановлена",
            "expired": "⌛ истекла",
            "cancelled": "❌ отменена",
        }.get(raw_status, "—")
        lines.append(
            f"<b>Подписка {index}</b> · {status}\n"
            f"Тариф: <b>{_subscription_plan_label(item.get('plan_code'))}</b>\n"
            f"Доступ до: <b>{_format_date(item.get('expires_at'))}</b>"
        )
    lines.append("\nВыберите подписку, чтобы увидеть устройства и управление.")
    return "\n\n".join(lines)


def subscription_detail(item: dict) -> str:
    raw_status = item.get("status")
    if raw_status == "active" and _date_expired(item.get("expires_at")):
        raw_status = "expired"
    status = {
        "active": "✅ активна",
        "pending": "⏳ оформляется",
        "suspended": "⛔ остановлена",
        "expired": "⌛ истекла",
        "cancelled": "❌ отменена",
    }.get(raw_status, "—")
    count = item.get("device_count")
    count_label = str(count) if isinstance(count, int) else "—"
    limit = int(item.get("device_limit") or 5)
    note = "\nУчёт устройств временно недоступен." if count is None else ""
    if item.get("device_blocked"):
        note += "\n⛔ Подписка заблокирована после превышения лимита."
    return (
        "<b>Подписка</b>\n\n"
        f"Статус: {status}\n"
        f"Тариф: <b>{_subscription_plan_label(item.get('plan_code'))}</b>\n"
        f"Доступ до: <b>{_format_date(item.get('expires_at'))}</b>\n"
        f"Устройств: <b>{count_label}/{limit}</b>{note}"
    )


def renewal_options(item: dict) -> str:
    label = _subscription_plan_label(item.get("plan_code"))
    old_price = item.get("legacy_pricing")
    return (
        f"<b>Продление · {label}</b>\n\n"
        f"Лимит остаётся прежним: <b>{item.get('device_limit', 5)} устройств</b>.\n"
        + (
            "Для этой существующей подписки сохранена прежняя цена.\n"
            if old_price
            else ""
        )
        + "Выберите срок продления этой же ссылки:"
    )


def choose_plan() -> str:
    return (
        "<b>Выберите тариф</b>\nЦены за 2, 5 и 10 устройств — на баннере.\n\n"
        "<b>⚡ Обычный VPN</b>\n"
        "Три подключения Нидерландов. Подходит для Wi‑Fi и обычного "
        "мобильного интернета.\n\n"
        "<b>🛡 Для регионов</b>\n"
        "Включает все подключения и дополнительный профиль «Белые списки». "
        "Он может работать стабильнее на мобильном интернете в городах с "
        "ограничениями связи."
    )


def choose_duration(access_tier: str) -> str:
    if access_tier == "standard":
        return (
            "<b>⚡ Обычный VPN</b>\n\n"
            "Три подключения Нидерландов.\n\n"
            "Выберите срок и количество устройств:"
        )
    return (
        "<b>🛡 Для регионов</b>\n\n"
        "Все подключения, включая профиль «Белые списки» для мобильных сетей "
        "с ограничениями.\n\n"
        "Выберите срок и количество устройств:"
    )


def payment(plan: Plan, order: dict | None = None) -> str:
    amount = int((order or {}).get("amount_rubles", plan.price_rubles))
    base_amount = int((order or {}).get("base_amount_rubles", plan.price_rubles))
    discount = int((order or {}).get("discount_amount_rubles", 0))
    promo_code = (order or {}).get("discount_promo_code")
    monthly = amount / max(plan.duration_days / 30, 1)
    price = f"Стоимость: <b>{amount} ₽</b>"
    if discount > 0:
        price = (
            f"Стоимость: <s>{base_amount} ₽</s> <b>{amount} ₽</b>\n"
            f"Промокод: <code>{html.escape(str(promo_code or '—'))}</code> · "
            f"скидка {discount} ₽"
        )
    return (
        f"<b>BALAGAN — {html.escape(plan.display_name)}</b>\n\n"
        f"{price}\n"
        f"Период: {plan.duration_days} дней · {plan.device_limit} устройств · "
        f"примерно {monthly:.0f} ₽/мес.\n\n"
        f"{_plan_description(plan)}\n\n"
        "Нажмите «Перейти к оплате». Платёж откроется на защищённой странице "
        "ЮKassa. После оплаты вернитесь в бот и нажмите «Проверить оплату».\n\n"
        "Доступ также активируется автоматически, даже если не нажимать проверку."
    )


def public_payment_notice() -> str:
    return (
        "🔒 <b>Оплата пока в закрытом тесте</b>\n\n"
        "Бот публичный: можно посмотреть тарифы, меню, инструкции и свой статус.\n\n"
        "Тестовая оплата доступна только администратору. Когда подключим "
        "платёжного провайдера, покупка появится здесь автоматически."
    )


def payment_accepted() -> str:
    return (
        "✅ <b>Оплата подтверждена</b>\n\n"
        "Доступ оформляется. Готовая подписка появится здесь автоматически."
    )


def payment_status(order: dict) -> str:
    status = order.get("status")
    if status == "pending":
        return (
            "⏳ <b>Платёж пока ожидается</b>\n\n"
            "Если вы уже оплатили, подождите несколько секунд и проверьте снова."
        )
    if status == "canceled":
        return (
            "❌ <b>Платёж отменён</b>\n\n"
            "Деньги не списаны. Вы можете выбрать тариф и создать новый платёж."
        )
    if status in {"paid", "provisioning", "retry_wait"}:
        return payment_accepted()
    if status == "active":
        return (
            "✅ <b>VPN-доступ активирован</b>\n\n"
            "Откройте раздел «Подписки», чтобы скопировать ссылку."
        )
    return "⚠️ Не удалось определить состояние платежа. Обратитесь в поддержку."


def subscription_ready(expires_at: str | None) -> str:
    expiry = _format_date(expires_at)
    return (
        "✅ <b>VPN-доступ готов</b>\n\n"
        f"Подписка активна до <b>{expiry}</b>.\n"
        "Скопируйте ссылку кнопкой ниже и добавьте её в Happ или Anywhere."
    )


def expiry_reminder(hours_left: int) -> str:
    remaining = "1 день" if hours_left == 24 else f"{hours_left} час"
    if hours_left == 6:
        remaining = "6 часов"
    return (
        "⏰ <b>Срок подписки скоро закончится</b>\n\n"
        f"До окончания осталось: <b>{remaining}</b>.\n"
        "Откройте раздел «Подписки», чтобы продлить доступ."
    )


def support(url: str) -> str:
    return (
        "💬 <b>Поддержка</b>\n\n"
        "По вопросам подключения и работы сервиса:\n"
        f"{html.escape(url)}"
    )


def terms(url: str) -> str:
    return f"📄 <b>Условия использования</b>\n\n{html.escape(url)}"


def error_unavailable() -> str:
    return "⚠️ Сервис временно недоступен. Попробуйте ещё раз через минуту."


def admin_menu() -> str:
    return "🛠 <b>Админ-панель</b>\n\nВыберите действие."


def admin_device_overages(items: list[dict]) -> str:
    if not items:
        return "✅ <b>Нарушители</b>\n\nАктивных превышений лимита нет."
    lines = ["⚠️ <b>Нарушители</b>", ""]
    for item in items[:30]:
        username = item.get("username")
        person = (
            f"@{html.escape(str(username).lstrip('@'))}"
            if username
            else str(item.get("telegram_id") or "неизвестен")
        )
        lines.append(
            f"{person} · Telegram ID <code>{item.get('telegram_id') or '—'}</code> · "
            f"Core #{item['subscription_id']} · "
            f"<b>{item['device_count']}/{item['device_limit']}</b>"
        )
    if len(items) > 30:
        lines.append(f"Показаны первые 30 из {len(items)}.")
    return "\n".join(lines)


def admin_reissue_status(data: dict) -> str:
    status = data.get("status")
    if status == "done":
        return (
            "✅ <b>Перевыпуск завершён</b>\n\n"
            f"Новая подписка #{data['replacement_subscription_id']}. "
            "Клиенту отправлена новая ссылка. Старая перестанет работать "
            f"после {_format_datetime(data.get('retire_at'))}."
        )
    if status == "failed":
        return "⚠️ <b>Перевыпуск не выполнен</b>. Старая подписка не затронута."
    return (
        "♻️ <b>Перевыпуск выполняется</b>\n\n"
        "Ждём применения новой подписки на нодах и публикации на edge. "
        "Пятиминутный срок старой ссылки ещё не начался."
    )


def admin_refresh_confirmation(scope: str) -> str:
    audience = (
        "активные личные подписки всех администраторов"
        if scope == "admins"
        else "все активные подписки, включая family"
    )
    return (
        "⚠️ <b>Подтвердите обновление</b>\n\n"
        f"Будут переизданы конфигурации: {audience}. "
        "Приостановленные подписки не затрагиваются. "
        "Обновление выполняется в фоне и может занять несколько минут."
    )


def admin_refresh_progress(data: dict) -> str:
    total = int(data["total"])
    processed = int(data["processed"])
    skipped = int(data["skipped"])
    status = data["status"]
    summary = f"Обработано: {processed}/{total}. Пропущено: {skipped}."
    if status == "complete":
        return (
            "✅ <b>Refresh complete</b>\n\n"
            f"{summary}\n"
            "Команды выполнены нодами; настроенная реплика подписок "
            "подтвердила новые конфигурации."
        )
    if status == "failed":
        return (
            "⚠️ <b>Refresh не завершился</b>\n\n"
            f"{summary}\n"
            "Одна из команд завершилась ошибкой или истекло время ожидания. "
            "Проверьте состояние Core и нод перед повторным запуском."
        )
    if status == "waiting_nodes":
        stage = (
            "Ноды применили: "
            f"{data.get('node_commands_succeeded', 0)}/"
            f"{data.get('node_commands_total', 0)}."
        )
    elif status == "waiting_replica":
        stage = (
            "Реплика msk1 подтвердила: "
            f"{data.get('replica_confirmed', 0)}/{total - skipped}."
        )
    else:
        stage = "Команды ещё ставятся в очередь."
    return (
        "🔄 <b>Refresh выполняется</b>\n\n"
        f"{summary}\n{stage}\n"
        "Нажмите кнопку ниже, чтобы проверить ход обновления."
    )


def discount_promo_list(items: list[dict]) -> str:
    if not items:
        return "🏷 <b>Скидочные промокоды</b>\n\nПромокодов пока нет. Нажмите «Создать»."
    active = sum(1 for item in items if item.get("is_active"))
    return (
        "🏷 <b>Скидочные промокоды</b>\n\n"
        f"Всего: <b>{len(items)}</b> · включено: <b>{active}</b>\n\n"
        "Выберите промокод для просмотра и редактирования."
    )


def discount_promo_item(data: dict, *, created: bool = False) -> str:
    heading = "✅ <b>Промокод создан</b>" if created else "🏷 <b>Промокод</b>"
    state = "включён" if data.get("is_active") else "отключён"
    permanent = int(data.get("duration_hours") or 0) == 0
    duration = "бессрочно" if permanent else f"{data['duration_hours']} ч"
    valid_until = (
        "бессрочно" if permanent else _format_datetime(data.get("valid_until"))
    )
    return (
        f"{heading}\n\n"
        f"Код: <code>{html.escape(str(data['code']))}</code>\n"
        f"Скидка: <b>{data['discount_percent']}%</b>\n"
        f"Срок: <b>{duration}</b>\n"
        f"Действует до: <b>{valid_until}</b>\n"
        f"Использовано: <b>{data['redemption_count']} / "
        f"{data['max_redemptions']}</b>\n"
        f"Статус: <b>{state}</b>"
    )


def discount_promo_create_prompt(*, error: bool = False) -> str:
    warning = "⚠️ Данные не приняты.\n\n" if error else ""
    return (
        f"{warning}➕ <b>Создание скидочного промокода</b>\n\n"
        "Отправьте одной строкой:\n"
        "<code>КОД СКИДКА_% ЧАСЫ ЛИМИТ</code>\n\n"
        "<code>0</code> часов — бессрочно.\n"
        "Пример: <code>SALE20 20 48 100</code>"
    )


def discount_promo_edit_prompt(data: dict, field: str) -> str:
    labels = {
        "discount_percent": "новый процент скидки (1–99)",
        "duration_hours": "новый срок действия в часах (0 — бессрочно, до 8760)",
        "max_redemptions": "новый общий лимит использований",
    }
    return (
        f"🏷 <code>{html.escape(str(data['code']))}</code>\n\nОтправьте {labels[field]}."
    )


def partner_stats(data: dict, bot_username: str) -> str:
    link = f"https://t.me/{bot_username}?start=ref_{data['ref_code']}"
    promo = html.escape(str(data.get("promo_code") or "—"))
    purchase_total = _whole_rubles(data.get("first_purchase_total_rubles", 0))
    return (
        "🤝 <b>Партнёрская программа</b>\n\n"
        f"Приведено пользователей: <b>{data['referred_users']}</b>\n"
        f"Сумма первых покупок: <b>{purchase_total}</b>\n\n"
        f"Ваша ссылка:\n<code>{html.escape(link)}</code>\n\n"
        f"Промокод: <code>{promo}</code>"
    )


def partner_admin_item(data: dict) -> str:
    if not data:
        return partner_admin_help()
    state = "включён" if data.get("is_active") else "отключён"
    purchase_total = _whole_rubles(data.get("first_purchase_total_rubles", 0))
    return (
        f"🤝 <b>{html.escape(str(data.get('name') or 'Партнёр'))}</b>\n"
        f"Код: <code>{html.escape(str(data.get('ref_code') or '—'))}</code>\n"
        f"Промокод: <code>{html.escape(str(data.get('promo_code') or '—'))}</code>\n"
        f"Статус: {state}\n"
        f"Приведено пользователей: <b>{data.get('referred_users', 0)}</b>\n"
        f"Сумма первых покупок: <b>{purchase_total}</b>"
    )


def partner_admin_list(items: list[dict]) -> str:
    rows = ["🤝 <b>Партнёры</b>", ""]
    rows.extend(partner_admin_item(item) for item in items[:20])
    if not items:
        rows.append("Партнёров пока нет.")
    elif len(items) > 20:
        rows.append(f"Показаны первые 20 из {len(items)}.")
    rows.extend(["", partner_admin_help()])
    return "\n\n".join(rows)


def partner_admin_help() -> str:
    return (
        "Команды:\n"
        "<code>/partner_create TELEGRAM_ID_ИЛИ_@USERNAME REF_CODE ПРОМО ИМЯ</code>\n"
        "Для поиска по username пользователь должен сначала запустить бота.\n"
        "Вместо промокода можно указать <code>-</code>.\n"
        "<code>/partner_toggle REF_CODE</code>\n"
        "<code>/partner_delete REF_CODE</code> — только если приглашённых ещё нет."
    )


def _whole_rubles(value: int | str | None) -> str:
    return f"{int(value or 0):,} ₽".replace(",", " ")


def _rubles(kopecks: int) -> str:
    rubles, remainder = divmod(int(kopecks), 100)
    formatted = f"{rubles:,}".replace(",", " ")
    return f"{formatted} ₽" if remainder == 0 else f"{formatted},{remainder:02d} ₽"


def admin_stats(data: dict) -> str:
    return (
        "📊 <b>Сводка BALAGAN</b>\n\n"
        f"Пользователей: <b>{data['customers']}</b>\n"
        f"Активных подписок: <b>{data['active_entitlements']}</b>\n"
        f"В обработке: <b>{data['provisioning']}</b>\n"
        f"Ожидают повтора: <b>{data['retry_wait']}</b>"
    )


def admin_audit(items: list[dict]) -> str:
    if not items:
        return "🧾 <b>Журнал действий</b>\n\nДействий пока нет."
    labels = {
        "entitlement.grant": "выдача",
        "entitlement.suspend": "остановка",
    }
    lines = ["🧾 <b>Последние действия</b>", ""]
    for item in items:
        label = labels.get(item.get("action"), item.get("action") or "—")
        created = _format_datetime(item.get("created_at"))
        lines.append(
            f"{created} · {html.escape(str(label))}\n"
            f"Админ <code>{item['actor_telegram_id']}</code> → "
            f"<code>{item['target_telegram_id']}</code>"
        )
    return "\n\n".join(lines)


def admin_grant_result(order: dict) -> str:
    status = order.get("status")
    renewal = order.get("operation") == "renew"
    if status == "active":
        heading = (
            "✅ <b>Подписка продлена</b>" if renewal else "✅ <b>Подписка выдана</b>"
        )
        detail = (
            "Core подтвердил новый срок. Ссылка подписки осталась прежней."
            if renewal
            else "Core подтвердил доступ. Пользователь получит подписку автоматически."
        )
    elif status == "retry_wait":
        heading = (
            "⚠️ <b>Продление ожидает повтора</b>"
            if renewal
            else "⚠️ <b>Выдача ожидает повтора</b>"
        )
        detail = "Billing повторит запрос к Core автоматически."
    elif status in {"paid", "provisioning"}:
        heading = (
            "⏳ <b>Продление выполняется</b>"
            if renewal
            else "⏳ <b>Выдача выполняется</b>"
        )
        detail = "Платёж подтверждён, Billing доводит доступ до Core."
    else:
        heading = "⚠️ <b>Неожиданный статус выдачи</b>"
        detail = f"Статус: <code>{html.escape(str(status or '—'))}</code>"
    return (
        f"{heading}\n\n{detail}\n"
        f"Order: <code>{html.escape(str(order['order_id']))}</code>"
    )


def admin_customer(data: dict) -> str:
    username = f"@{html.escape(data['username'])}" if data.get("username") else "—"
    name = html.escape(data.get("full_name") or "—")
    status = {
        "active": "✅ активна",
        "suspended": "⛔ остановлена",
        "none": "— подписки нет",
    }.get(data.get("entitlement_status"), "—")
    tier = "Для регионов" if data.get("access_tier") == "regions" else "Обычный VPN"
    subscription = "доступна" if data.get("subscription_url") else "нет"
    return (
        "📋 <b>Карточка пользователя</b>\n\n"
        f"Telegram ID: <code>{data['telegram_id']}</code>\n"
        f"Username: {username}\n"
        f"Имя: {name}\n"
        f"Подписка: {status}\n"
        f"Тариф: <b>{tier}</b>\n"
        f"Действует до: <b>{_format_date(data.get('entitlement_expires_at'))}</b>\n"
        f"Ссылка подписки: <b>{subscription}</b>\n"
    )


def admin_prompt(action: str) -> str:
    labels = {
        "search": "🔎 Отправьте @username или Telegram ID пользователя.",
        "grant": "🎫 Отправьте @username или Telegram ID получателя.",
        "suspend": "⛔ Отправьте @username или Telegram ID пользователя.",
        "reissue": "♻️ Отправьте @username или Telegram ID пользователя.",
    }
    return labels[action]


def active_subscription_url(customer: dict | None) -> str | None:
    if not _active(customer):
        return None
    if int(customer.get("subscription_count", 1)) > 1:
        return None
    return customer.get("subscription_url") if customer else None


def _plan_description(plan: Plan) -> str:
    if plan.access_tier == "regions":
        return (
            "Все подключения, включая профиль «Белые списки» для более "
            "устойчивой работы "
            "на мобильном интернете при региональных ограничениях."
        )
    return "Три обычных подключения Нидерландов."


def _active(customer: dict | None) -> bool:
    if not customer or not customer.get("subscription_url"):
        return False
    status = customer.get("entitlement_status")
    if status not in {None, "active"}:
        return False
    raw_expiry = customer.get("entitlement_expires_at")
    if not raw_expiry:
        return False
    expiry = datetime.fromisoformat(raw_expiry.replace("Z", "+00:00"))
    now = datetime.now(expiry.tzinfo)
    return expiry > now


def _expired(customer: dict | None) -> bool:
    if not customer or not customer.get("subscription_url"):
        return False
    return customer.get("entitlement_status") == "expired" or _date_expired(
        customer.get("entitlement_expires_at")
    )


def _date_expired(raw: str | None) -> bool:
    if not raw:
        return False
    expiry = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    return expiry <= datetime.now(expiry.tzinfo)


def _expiry(customer: dict | None) -> str:
    return _format_date(customer.get("entitlement_expires_at") if customer else None)


def _subscription_plan_label(plan_code: str | None) -> str:
    historical = {
        "std_m1": "Обычный 1 мес",
        "std_m3": "Обычный 3 мес",
        "std_m12": "Обычный 12 мес",
        "std_m6": "Обычный 6 мес",
        "reg_m1": "Регионы 1 мес",
        "reg_m3": "Регионы 3 мес",
        "reg_m12": "Регионы 12 мес",
        "reg_m6": "Регионы 6 мес",
    }.get(plan_code)
    if historical is not None:
        return historical
    match = re.fullmatch(r"(std|reg)_d(2|5|10)_m(1|3|6)", plan_code or "")
    if match is None:
        return "—"
    tier, devices, months = match.groups()
    return f"{'Обычный' if tier == 'std' else 'Регионы'} {months} мес · {devices} уст."


def _format_date(raw: str | None) -> str:
    if not raw:
        return "—"
    return datetime.fromisoformat(raw.replace("Z", "+00:00")).strftime("%d.%m.%Y")


def _format_datetime(raw: str | None) -> str:
    if not raw:
        return "—"
    return datetime.fromisoformat(raw.replace("Z", "+00:00")).strftime("%d.%m %H:%M")

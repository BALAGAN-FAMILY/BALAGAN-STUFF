from __future__ import annotations

import html
from datetime import datetime

from .billing_client import Plan

WELCOME = (
    "👋 <b>Добро пожаловать в BALAGAN VPN</b>\n\n"
    "Здесь вы можете:\n\n"
    "🌐 Подключить VPN\n"
    "📱 Получить инструкцию для своего устройства\n"
    "📅 Управлять подпиской\n"
    "💬 Связаться с поддержкой"
)

PRE_START_DESCRIPTION = (
    "👋 Добро пожаловать в BALAGAN VPN\n\n"
    "Здесь вы можете:\n\n"
    "🌐 Подключить VPN\n"
    "📱 Получить инструкцию для своего устройства\n"
    "📅 Управлять подпиской\n"
    "💬 Связаться с поддержкой @balagan_support"
)

INSTRUCTIONS = (
    "<b>Как подключиться</b>\n\n"
    "1. Установите Happ или Hiddify.\n"
    "2. Откройте раздел «🌐 Мой VPN».\n"
    "3. Нажмите «Скопировать подписку».\n"
    "4. Добавьте ссылку в приложение как подписку.\n"
    "5. Выберите профиль <b>BALAGAN</b> и подключитесь.\n\n"
    "Если новые подключения не появились — обновите подписку в приложении."
)

FAQ = (
    "❔ <b>Частые вопросы</b>\n\n"
    "<b>Какие устройства поддерживаются?</b>\n"
    "📱 iPhone и Android\n"
    "💻 Windows, macOS и Linux\n\n"
    "<b>Какие подключения входят в подписку?</b>\n"
    "XHTTP, gRPC и VLESS TCP. Приложение выберет доступный вариант.\n\n"
    "<b>VPN-трафик проходит через Telegram или Core?</b>\n"
    "Нет. После получения подписки трафик идёт напрямую на VPN-ноду.\n\n"
    "<b>Платежи уже работают?</b>\n"
    "Да. Оплата проходит на защищённой странице ЮKassa, после чего бот "
    "автоматически создаёт или продлевает доступ.\n\n"
    "<b>Не получается подключиться?</b>\n"
    "Откройте раздел «💬 Поддержка» — поможем с настройкой."
)


def main_menu(customer: dict | None) -> str:
    lines = ["<b>Главное меню</b>", ""]
    if _active(customer):
        lines.extend(["Статус: ✅ активен", f"До: {_expiry(customer)}"])
    else:
        lines.append("Статус: подписки пока нет")
    tier = customer.get("access_tier") if customer else None
    tier_name = "Для регионов" if tier == "regions" else "Обычный VPN"
    lines.append("")
    if _active(customer):
        lines.append(f"Тариф: {tier_name}")
    lines.extend(
        ["Сервер: 🇳🇱 Нидерланды", "Подключения: XHTTP · gRPC · VLESS"]
    )
    return "\n".join(lines)


def my_vpn(customer: dict | None) -> str:
    if not _active(customer):
        return (
            "<b>Подписка BALAGAN</b>\n\n"
            "Статус: подписки пока нет\n"
            "Сервер: 🇳🇱 Нидерланды\n\n"
            "Выберите тариф в разделе «💳 Оплата». После успешной оплаты "
            "доступ появится здесь автоматически."
        )
    return (
        "<b>Подписка BALAGAN</b>\n\n"
        "Статус: ✅ активна\n"
        f"Действует до: <b>{_expiry(customer)}</b>\n\n"
        f"Тариф: <b>{_tier_name(customer)}</b>\n"
        "🇳🇱 Нидерланды\n"
        f"⚡ {_tier_profiles(customer)}\n\n"
        "Ссылка подписки персональная — не пересылайте её другим."
    )


def choose_plan() -> str:
    return (
        "<b>Выберите тариф</b>\n\n"
        "<b>⚡ Обычный VPN</b>\n"
        "Три подключения Нидерландов без CDN. Подходит для Wi‑Fi и обычного "
        "мобильного интернета.\n\n"
        "<b>🛡 Для регионов + CDN</b>\n"
        "Включает все подключения и дополнительный CDN-профиль «Белые списки». "
        "Он может работать стабильнее на мобильном интернете в городах с "
        "ограничениями связи."
    )


def choose_duration(access_tier: str) -> str:
    if access_tier == "standard":
        return (
            "<b>⚡ Обычный VPN</b>\n\n"
            "Три подключения Нидерландов без CDN.\n\n"
            "Выберите срок подписки:"
        )
    return (
        "<b>🛡 Для регионов + CDN</b>\n\n"
        "Все подключения, включая профиль «Белые списки» для мобильных сетей "
        "с ограничениями.\n\n"
        "Выберите срок подписки:"
    )


def payment(plan: Plan) -> str:
    monthly = plan.price_kopecks / 100 / max(plan.duration_days / 30, 1)
    return (
        f"<b>BALAGAN — {html.escape(plan.display_name)}</b>\n\n"
        f"Стоимость: <b>{plan.price_rubles} ₽</b>\n"
        f"Период: {plan.duration_days} дней · примерно {monthly:.0f} ₽/мес.\n\n"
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
        "Billing уже создаёт или продлевает доступ через Core. Готовая подписка "
        "появится в этой карточке автоматически."
    )


def payment_status(order: dict) -> str:
    status = order.get("status")
    order_id = html.escape(str(order.get("order_id") or "—"))
    if status == "pending":
        return (
            "⏳ <b>Платёж пока ожидается</b>\n\n"
            "Если вы уже оплатили, подождите несколько секунд и проверьте снова.\n"
            f"Заказ: <code>{order_id}</code>"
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
            "Откройте раздел «🌐 Мой VPN», чтобы скопировать подписку."
        )
    return "⚠️ Не удалось определить состояние платежа. Обратитесь в поддержку."


def subscription_ready(expires_at: str | None) -> str:
    expiry = _format_date(expires_at)
    return (
        "✅ <b>VPN-доступ готов</b>\n\n"
        f"Подписка активна до <b>{expiry}</b>.\n"
        "Нажмите кнопку ниже, скопируйте ссылку и добавьте её в Happ или Hiddify."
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
    if status == "active":
        heading = "✅ <b>Подписка выдана</b>"
        detail = "Core подтвердил доступ. Пользователь получит подписку автоматически."
    elif status == "retry_wait":
        heading = "⚠️ <b>Выдача ожидает повтора</b>"
        detail = "Billing повторит запрос к Core автоматически."
    elif status in {"paid", "provisioning"}:
        heading = "⏳ <b>Выдача выполняется</b>"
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
    return (
        "📋 <b>Карточка пользователя</b>\n\n"
        f"Telegram ID: <code>{data['telegram_id']}</code>\n"
        f"Username: {username}\n"
        f"Имя: {name}\n"
        f"Подписка: {status}\n"
        f"Действует до: <b>{_format_date(data.get('entitlement_expires_at'))}</b>\n"
        f"Core user: {'да' if data.get('core_user_id') else 'нет'}"
    )


def admin_prompt(action: str) -> str:
    labels = {
        "search": "🔎 Отправьте @username или Telegram ID пользователя.",
        "grant": "🎫 Отправьте @username или Telegram ID получателя.",
        "suspend": "⛔ Отправьте @username или Telegram ID пользователя.",
    }
    return labels[action]


def active_subscription_url(customer: dict | None) -> str | None:
    if not _active(customer):
        return None
    return customer.get("subscription_url") if customer else None


def _tier_name(customer: dict) -> str:
    return "Для регионов" if customer.get("access_tier") == "regions" else "Обычный VPN"


def _tier_profiles(customer: dict) -> str:
    profiles = "XHTTP · gRPC · VLESS TCP"
    if customer.get("access_tier") == "regions":
        profiles += " · CDN"
    return profiles


def _plan_description(plan: Plan) -> str:
    if plan.access_tier == "regions":
        return (
            "Все подключения, включая CDN-профиль для более устойчивой работы "
            "на мобильном интернете при региональных ограничениях."
        )
    return "Три обычных подключения Нидерландов без CDN."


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


def _expiry(customer: dict | None) -> str:
    return _format_date(customer.get("entitlement_expires_at") if customer else None)


def _format_date(raw: str | None) -> str:
    if not raw:
        return "—"
    return datetime.fromisoformat(raw.replace("Z", "+00:00")).strftime("%d.%m.%Y")


def _format_datetime(raw: str | None) -> str:
    if not raw:
        return "—"
    return datetime.fromisoformat(raw.replace("Z", "+00:00")).strftime(
        "%d.%m %H:%M"
    )

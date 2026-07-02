"""Все тексты сообщений бота."""
from datetime import datetime, timezone

from app.backend_client import Plan, Subscription


def welcome(full_name: str | None) -> str:
    name = full_name or "друг"
    return (
        f"👋 Привет, {name}!\n\n"
        "Я — бот сервиса <b>BALAGAN VPN</b>.\n"
        "Быстрый, надёжный, без лишних вопросов.\n\n"
        "Выбери действие в меню ниже:"
    )


def already_registered(full_name: str | None) -> str:
    name = full_name or "друг"
    return (
        f"👋 С возвращением, {name}!\n\n"
        "Выбери действие в меню:"
    )


def choose_plan() -> str:
    return (
        "💳 <b>Выбери тариф</b>\n\n"
        "Все тарифы включают:\n"
        "• Безлимитный трафик\n"
        "• Несколько серверов (NL, DE и др.)\n"
        "• Поддержка iOS, Android, Windows, macOS\n"
        "• Один токен подписки на все устройства\n\n"
        "👇 Выбери период:"
    )


def payment_initiated(plan: Plan, payment_url: str) -> str:
    return (
        f"💳 <b>Оплата тарифа «{plan.display_name}»</b>\n\n"
        f"Сумма: <b>{plan.price_rubles}₽</b>\n"
        f"Период: <b>{plan.duration_days} дней</b>\n\n"
        "Нажми кнопку ниже, чтобы перейти к оплате.\n"
        "После оплаты нажми <b>«Проверить оплату»</b>."
    )


def payment_pending() -> str:
    return (
        "⏳ Платёж ещё не поступил.\n\n"
        "Попробуй снова через несколько секунд.\n"
        "Если ты уже оплатил — подожди 1–2 минуты."
    )


def payment_confirmed() -> str:
    return (
        "✅ <b>Оплата подтверждена!</b>\n\n"
        "Твой VPN активирован. Серверы подготавливаются — это займёт до 1 минуты.\n\n"
        "Перейди в «🌐 Мой VPN», чтобы получить ссылку на подписку."
    )


def subscription_active(sub: Subscription) -> str:
    if sub.expires_at:
        from datetime import timezone
        now = datetime.now(tz=timezone.utc)
        days = max(0, (sub.expires_at - now).days)
        expires_str = sub.expires_at.strftime("%d.%m.%Y")
        days_str = f"осталось {days} дн." if days > 0 else "истекает сегодня"
        return (
            "🌐 <b>Твоя подписка активна</b>\n\n"
            f"📅 Действует до: <b>{expires_str}</b> ({days_str})\n\n"
            "Нажми <b>«Получить ссылку»</b>, чтобы скопировать ссылку подписки."
        )
    return (
        "🌐 <b>Твоя подписка активна</b>\n\n"
        "Нажми <b>«Получить ссылку»</b>, чтобы скопировать ссылку подписки."
    )


def subscription_inactive() -> str:
    return (
        "😔 <b>Активной подписки нет</b>\n\n"
        "Оформи VPN-подписку, чтобы начать пользоваться сервисом."
    )


def subscription_link(sub_url: str) -> str:
    return (
        "📋 <b>Ссылка на подписку</b>\n\n"
        "<b>Скопируй и добавь в приложение:</b>\n"
        f"<code>{sub_url}</code>\n\n"
        "Ссылка работает во всех поддерживаемых клиентах.\n"
        "Для обновления настроек просто обнови подписку в приложении."
    )


def reissue_warning() -> str:
    return (
        "⚠️ <b>Перевыпуск ссылки подписки</b>\n\n"
        "После перевыпуска старая ссылка <b>перестанет работать</b>.\n"
        "Нужно будет заново добавить новую ссылку во все приложения.\n\n"
        "Продолжить?"
    )


def reissue_done(sub_url: str) -> str:
    return (
        "✅ <b>Ссылка перевыпущена</b>\n\n"
        "Новая ссылка на подписку:\n"
        f"<code>{sub_url}</code>\n\n"
        "Добавь её заново во все свои устройства."
    )


def instructions() -> str:
    return (
        "📱 <b>Как подключиться к BALAGAN VPN</b>\n\n"
        "<b>1. Установи приложение:</b>\n"
        "• <b>iOS:</b> <a href='https://apps.apple.com/app/streisand/id6450534064'>Streisand</a> или <a href='https://apps.apple.com/app/shadowrocket/id932747118'>Shadowrocket</a>\n"
        "• <b>Android:</b> <a href='https://play.google.com/store/apps/details?id=com.v2ray.ang'>v2rayNG</a> или <a href='https://github.com/hiddify/hiddify-next/releases'>Hiddify</a>\n"
        "• <b>Windows / macOS:</b> <a href='https://github.com/hiddify/hiddify-next/releases'>Hiddify</a>\n\n"
        "<b>2. Получи ссылку подписки:</b>\n"
        "Перейди в «🌐 Мой VPN» → «Получить ссылку»\n\n"
        "<b>3. Добавь подписку в приложение:</b>\n"
        "Скопируй ссылку и добавь через «Добавить подписку» в приложении\n\n"
        "<b>4. Подключись</b> к любому серверу из списка"
    )


def faq() -> str:
    return (
        "❔ <b>FAQ — Частые вопросы</b>\n\n"
        "<b>🔐 Безопасно ли?</b>\n"
        "Да. Используем протокол VLESS+Reality — трафик выглядит как обычный HTTPS.\n\n"
        "<b>📱 На скольких устройствах работает?</b>\n"
        "На 2 устройствах одновременно.\n\n"
        "<b>🌍 Какие серверы?</b>\n"
        "Нидерланды, Германия — список расширяется.\n\n"
        "<b>💳 Возврат средств?</b>\n"
        "В течение 24 часов с момента оплаты, если VPN не работает.\n"
        "Напиши в поддержку.\n\n"
        "<b>📶 Безлимит?</b>\n"
        "Да, трафик не ограничен."
    )


def support_text(support_url: str) -> str:
    return (
        "💬 <b>Поддержка BALAGAN VPN</b>\n\n"
        f"Напиши нам: {support_url}\n\n"
        "Время ответа: обычно до 2 часов."
    )


def expiry_reminder(days_left: int) -> str:
    if days_left == 0:
        return (
            "🔴 <b>Подписка истекает сегодня!</b>\n\n"
            "Продли сейчас, чтобы не потерять доступ.\n"
            "Нажми «💳 Оплата» в меню."
        )
    return (
        f"⚠️ <b>Подписка истекает через {days_left} дн.</b>\n\n"
        "Не забудь продлить, чтобы не потерять доступ.\n"
        "Нажми «💳 Оплата» в меню."
    )


# ------------------------------------------------------------------
# Admin
# ------------------------------------------------------------------

def admin_stats(user_count: int, active_count: int) -> str:
    return (
        "📊 <b>Статистика BALAGAN VPN</b>\n\n"
        f"👤 Пользователей: <b>{user_count}</b>\n"
        f"✅ Активных подписок: <b>{active_count}</b>"
    )


def admin_checksub_active(telegram_id: int, sub: "Subscription") -> str:
    expires = sub.expires_at.strftime("%d.%m.%Y %H:%M") if sub.expires_at else "—"
    days = sub.days_left if sub.days_left is not None else "—"
    return (
        f"✅ <b>Подписка пользователя {telegram_id}</b>\n\n"
        f"Статус: <b>активна</b>\n"
        f"Истекает: <b>{expires}</b>\n"
        f"Осталось: <b>{days} дн.</b>"
    )


def admin_checksub_none(telegram_id: int) -> str:
    return f"❌ У пользователя <b>{telegram_id}</b> нет активной подписки."


def admin_getlink(telegram_id: int, sub_url: str) -> str:
    return (
        f"🔗 <b>Ссылка пользователя {telegram_id}:</b>\n"
        f"<code>{sub_url}</code>"
    )


def admin_grant_ok(telegram_id: int, days: int) -> str:
    return f"✅ Пользователю <b>{telegram_id}</b> выдано <b>{days} дней</b> подписки."


def admin_ban_ok(telegram_id: int) -> str:
    return f"🔴 Пользователь <b>{telegram_id}</b> заблокирован."


def admin_unban_ok(telegram_id: int) -> str:
    return f"✅ Пользователь <b>{telegram_id}</b> разблокирован."


def admin_user_not_found(telegram_id: int) -> str:
    return f"❌ Пользователь <b>{telegram_id}</b> не найден."


def error_backend_unavailable() -> str:
    return "⚠️ Сервер временно недоступен. Попробуй позже."


def error_generic() -> str:
    return "❌ Что-то пошло не так. Попробуй позже."

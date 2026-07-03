"""User-facing text copy for the Telegram bot."""
from __future__ import annotations

from app.backend_client import Plan, Subscription

START = (
    "👋 Добро пожаловать в BALAGAN VPN\n\n"
    "Здесь вы можете:\n\n"
    "🌐 Подключить VPN\n"
    "📱 Получить инструкцию для своего устройства\n"
    "📅 Управлять подпиской\n"
    "💬 Связаться с поддержкой"
)

HELP = (
    "<b>Как подключиться</b>\n\n"
    "1. Установите приложение.\n"
    "2. Нажмите «Подключить» и скопируйте ссылку.\n"
    "3. Добавьте ссылку как подписку.\n"
    "4. Выберите профиль <b>BALAGAN</b>.\n\n"
    "Если новые серверы не появились автоматически — обновите подписку в приложении."
)

FAQ = (
    "❔ FAQ\n\n"
    "<b>В безопасности ли мои данные?</b>\n"
    "Да. Для подключения используется VLESS Reality — современный протокол, "
    "который обеспечивает защищённое соединение и шифрует передаваемые данные.\n\n"
    "<b>Какие устройства поддерживаются?</b>\n"
    "📱 iPhone и Android\n"
    "💻 Windows и macOS\n\n"
    "<b>Сколько устройств можно подключить?</b>\n"
    "По умолчанию подписка работает на 2 устройствах одновременно.\n\n"
    "<b>Есть ли возврат?</b>\n"
    "Да. Если в течение 3 дней возникла техническая проблема, которую мы не смогли "
    "решить, мы вернём деньги.\n\n"
    "<b>Не получается подключиться?</b>\n"
    "Напишите в поддержку — поможем с настройкой и постараемся решить проблему "
    "как можно быстрее.\n\n"
    "<b>Будет ли собственное приложение?</b>\n"
    "Да, мы уже работаем над этим.\n\n"
    "<b>❔ Где найти документы сервиса?</b>\n"
    "Публичная оферта, политика конфиденциальности и контакты поддержки доступны "
    "на сайте:\n\n"
    "https://balaganet.ru"
)

BUY_PROMPT = "<b>Выберите тариф</b>"

PAYMENTS_DISABLED = (
    "Платежи временно недоступны.\n"
    "Попробуй позже или напиши администратору."
)

TARIFF_NOT_FOUND = "Тариф не найден. Попробуй ещё раз."


def welcome(full_name: str | None = None) -> str:
    return START


def already_registered(full_name: str | None = None) -> str:
    return START


def support_text(support_url: str) -> str:
    handle = support_url.removeprefix("https://t.me/")
    if not handle.startswith("@") and "://" not in handle:
        handle = f"@{handle}"
    return f"💬 Поддержка\n\nПо всем вопросам:\n{handle}"


def _format_expire_date(sub: Subscription | None) -> str:
    if sub is None or sub.expires_at is None:
        return "—"
    return sub.expires_at.strftime("%d.%m.%Y")


def _is_active(sub: Subscription | None) -> bool:
    return bool(sub and sub.is_active)


def main_menu_text(sub: Subscription | None) -> str:
    lines = ["<b>Главное меню</b>", ""]
    if _is_active(sub):
        lines.append("Статус: активен")
        lines.append(f"До: {_format_expire_date(sub)}")
    else:
        lines.append("Статус: нет подписки")
    lines.append("Серверы: 🇳🇱 🇩🇪")
    return "\n".join(lines)


def my_vpn_text(sub: Subscription | None) -> str:
    if not _is_active(sub):
        return (
            "<b>Подписка:</b>\n"
            "BALAGAN\n\n"
            "Статус: нет подписки\n"
            "Серверы: 🇳🇱 🇩🇪"
        )

    lines = [
        "<b>Подписка:</b>",
        "BALAGAN",
        "",
        "Статус: активен",
        f"До: {_format_expire_date(sub)}",
        "Устройств: 2",
        "Серверов: 2",
        "",
        "🇳🇱 Нидерланды",
        "🇩🇪 Германия",
    ]
    return "\n".join(lines)


def choose_plan() -> str:
    return BUY_PROMPT


def payment_initiated(plan: Plan, payment_url: str) -> str:
    price_per_month = plan.price_kopecks / 100 / max(plan.duration_days / 30, 1)
    return (
        f"<b>BALAGAN — {plan.display_name}</b>\n\n"
        f"Доступ к VPN на {plan.duration_days} дней — это {price_per_month:.0f} ₽/мес.\n"
        "Подписка BALAGAN для подключения.\n\n"
        "Нажмите «Оплатить», затем вернитесь и проверьте оплату."
    )


def payment_pending() -> str:
    return (
        "⏳ Платёж ещё не поступил.\n\n"
        "Попробуй снова через несколько секунд.\n"
        "Если ты уже оплатил — подожди 1–2 минуты."
    )


def payment_confirmed() -> str:
    return (
        "✅ <b>Оплата подтверждена.</b>\n\n"
        "Подписка активирована. Если серверы не появились сразу — обновите подписку "
        "в приложении через минуту."
    )


def subscription_active(sub: Subscription) -> str:
    return my_vpn_text(sub)


def subscription_inactive() -> str:
    return my_vpn_text(None)


def subscription_link(sub_url: str) -> str:
    return (
        "<b>Подключение BALAGAN</b>\n\n"
        "Нажмите «Подключить», чтобы скопировать ссылку подписки.\n"
        "Добавьте её в приложение как подписку."
    )


def reissue_warning() -> str:
    return (
        "⚠️ <b>Перевыпуск ссылки подписки</b>\n\n"
        "После перевыпуска старая ссылка перестанет работать.\n"
        "Нужно будет заново добавить новую ссылку во все приложения.\n\n"
        "Продолжить?"
    )


def reissue_done(sub_url: str) -> str:
    return (
        "✅ <b>Ссылка перевыпущена</b>\n\n"
        "Нажмите «Подключить», чтобы скопировать новую ссылку подписки."
    )


def instructions() -> str:
    return HELP


def faq() -> str:
    return FAQ


def expiry_reminder(days_left: int) -> str:
    if days_left == 0:
        return (
            "🔴 <b>Подписка истекает сегодня!</b>\n\n"
            "Продли сейчас, чтобы не потерять доступ."
        )
    return (
        f"⚠️ <b>Подписка истекает через {days_left} дн.</b>\n\n"
        "Не забудь продлить, чтобы не потерять доступ."
    )


def admin_stats(user_count: int, active_count: int) -> str:
    return (
        "<b>Статистика</b>\n"
        "━━━━━━━━━━━━━━━━━━━━\n"
        f"Пользователей в боте: <b>{user_count}</b>\n"
        f"Активных подписок: <b>{active_count}</b>"
    )


def admin_checksub_active(telegram_id: int, sub: Subscription) -> str:
    expires = sub.expires_at.strftime("%d.%m.%Y %H:%M") if sub.expires_at else "—"
    days = sub.days_left if sub.days_left is not None else "—"
    return (
        f"Статус <code>{telegram_id}</code>:\n"
        "━━━━━━━━━━━━━━━━━━━━\n\n"
        "Панель: ✅ active\n"
        f"Истекает: <b>{expires}</b>\n"
        f"Осталось: <b>{days} дн.</b>"
    )


def admin_checksub_none(telegram_id: int) -> str:
    return (
        f"Статус <code>{telegram_id}</code>:\n\n"
        "Панель: <b>не найден</b>\n"
        "Бот: нет активной подписки"
    )


def admin_getlink(telegram_id: int, sub_url: str) -> str:
    return (
        "<b>Production subscription URL</b>\n"
        f"<code>{sub_url}</code>\n\n"
        f"telegram_id: <code>{telegram_id}</code>"
    )


def admin_grant_ok(telegram_id: int, days: int) -> str:
    if days == 0:
        return f"Выдана <b>бессрочная</b> подписка пользователю <code>{telegram_id}</code>."
    return f"Выдано <b>{days} дн.</b> пользователю <code>{telegram_id}</code>."


def admin_ban_ok(telegram_id: int) -> str:
    return f"✅ Готово: <code>{telegram_id}</code> отключён."


def admin_unban_ok(telegram_id: int) -> str:
    return f"✅ Готово: <code>{telegram_id}</code> включён."


def admin_user_not_found(telegram_id: int) -> str:
    return f"❌ Пользователь <code>{telegram_id}</code> не найден."


def error_backend_unavailable() -> str:
    return "⚠️ Сервер временно недоступен. Попробуй позже."


def error_generic() -> str:
    return "❌ Что-то пошло не так. Попробуй позже."

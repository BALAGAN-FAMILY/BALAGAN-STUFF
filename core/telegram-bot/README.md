# BALAGAN Telegram Bot

Новый независимый Telegram UI для актуального Billing API. Исторический
root-каталог `telegram_bot` не используется.

Бот регистрирует customer, показывает единый dashboard, тарифы, инструкции,
FAQ и поддержку. Интерфейс публичен, но в test deployment кнопка оплаты доступна
только Telegram ID из `BALAGAN_BOT_ADMIN_IDS`; Billing повторно проверяет свой
`BALAGAN_BILLING_TEST_PAYER_IDS`. После автоматического provisioning Bot забирает
durable notification, отправляет subscription URL и только затем выполняет ack.
Restart между оплатой и отправкой ссылки не теряет уведомление. Недоступный
Telegram chat не блокирует доставку следующих notification.

В личном чате Bot хранит message ID одной редактируемой актуальной карточки.
`/start` восстанавливает её при необходимости, а навигация, ошибки, admin panel
и notification обновляют только эту карточку. Админ-панель доступна через
`/admin` и кнопку `🛠 Админ`, которая
появляется только для ID из `BALAGAN_BOT_ADMIN_IDS`.

После административной остановки Bot продолжает показывать подписку и её
оплаченный срок со статусом `⛔ остановлена`. Быстрая кнопка подключения скрыта,
пока доступ не включён снова; остановка не выглядит как удаление подписки.

Служебная выдача принимает username пользователя, который запускал Bot, либо
любой корректный числовой Telegram ID. Для нового ID Billing автоматически
создаёт customer. Admin search показывает статус, тариф и закрытую кнопку
копирования subscription URL. Экран выбора
тарифа защищён от двойного callback idempotency token; после выдачи панель
показывает фактический статус order и журнал административных действий.

## Проверка

```bash
python3.12 -m venv .venv
.venv/bin/pip install -e './core/telegram-bot[dev]'
.venv/bin/pytest core/telegram-bot/tests
.venv/bin/ruff check core/telegram-bot/src core/telegram-bot/tests
```

Перед реальным запуском token необходимо перевыпустить через BotFather. В Git
хранятся только placeholders; bot token, service key и admin IDs передаются
через `/etc/balagan/telegram-bot/bot.env` с mode `0600`.

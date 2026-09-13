# BALAGAN Telegram Bot

Новый независимый Telegram UI для актуального Billing API. Исторический
root-каталог `telegram_bot` не используется.

Бот регистрирует customer, показывает единый dashboard, тарифы, инструкции и
поддержку. В test deployment Billing дополнительно ограничивает оплату списком
`BALAGAN_BILLING_TEST_PAYER_IDS`. После автоматического provisioning Bot забирает
durable notification, отправляет subscription URL и только затем выполняет ack.
Restart между оплатой и отправкой ссылки не теряет уведомление. Недоступный
Telegram chat не блокирует доставку следующих notification.

При продлении экран длительности возвращает кнопкой `« К подпискам`. За 24 часа,
6 часов и 1 час до окончания Billing выдаёт durable notification, а Bot
отправляет отдельное сообщение-напоминание, не заменяя dashboard пользователя.

В личном чате Bot хранит message ID одной редактируемой актуальной карточки.
`/start` восстанавливает её при необходимости, а навигация, ошибки, admin panel
и notification обновляют только эту карточку. Админ-панель доступна через
`/admin` и кнопку `🛠 Админ`, которая появляется только при
`customers.is_admin = TRUE` в Billing. Перед каждым действием Bot заново читает
customer, а Billing повторно проверяет оператора по `X-Actor-Telegram-Id`.

После административной остановки главная карточка показывает статус
`⛔ остановлена` и оплаченный срок, но запись исчезает из пользовательской
вкладки «Подписки». Быстрая кнопка подключения также скрыта до нового включения.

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
хранятся только placeholders; bot token и service key передаются через
`/etc/balagan/telegram-bot/bot.env` с mode `0600`. Права администратора меняются
в таблице `customers` и не требуют перезапуска Bot.

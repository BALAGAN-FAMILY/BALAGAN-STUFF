# BALAGAN Telegram Bot

Новый независимый Telegram UI для актуального Billing API. Исторический
root-каталог `telegram_bot` не используется.

Бот регистрирует customer, показывает dashboard, тарифы, «Мой VPN», инструкции,
FAQ и поддержку. Интерфейс публичен, но в test deployment кнопка оплаты доступна
только Telegram ID из `BALAGAN_BOT_ADMIN_IDS`; Billing повторно проверяет свой
`BALAGAN_BILLING_TEST_PAYER_IDS`. После автоматического provisioning Bot забирает
durable notification, отправляет subscription URL и только затем выполняет ack.
Restart между оплатой и отправкой ссылки не теряет уведомление.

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

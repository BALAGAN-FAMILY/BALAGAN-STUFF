# BALAGAN Telegram Bot

Новый независимый Telegram UI для актуального Billing API. Исторический
root-каталог `telegram_bot` не используется.

Бот регистрирует customer, получает тарифы, создаёт order и показывает внешний
checkout URL. После webhook и автоматического provisioning он забирает durable
notification из Billing, отправляет subscription URL и только затем выполняет
ack. Restart между оплатой и отправкой ссылки не теряет уведомление.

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

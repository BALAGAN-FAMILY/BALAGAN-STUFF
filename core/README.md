# BALAGAN Core

- `control-plane` — новый FastAPI Core MVP с PostgreSQL, transactional outbox,
  node registry/WSS gateway, reconciliation и Subscription API.
- `billing` — независимый API тарифов, orders, payment events, provisioning
  retry и notification outbox. Пока доступен только безопасный test adapter;
  production adapter выбирается между ЮKassa и Robokassa отдельно.
- `telegram-bot` — новый Telegram UI, который работает только через Billing API
  и автоматически доставляет subscription URL из notification outbox.

Существующие root-каталоги `backend`, `sub_hub`, `telegram_bot` и `provisioner`
сохраняются как исходный код прежней архитектуры и не импортируются новым Core.

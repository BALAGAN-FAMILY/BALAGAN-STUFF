# BALAGAN Core

- `control-plane` — новый FastAPI Core MVP с PostgreSQL, transactional outbox,
  node registry/WSS gateway, reconciliation и Subscription API.

Существующие root-каталоги `backend`, `sub_hub`, `telegram_bot` и `provisioner`
сохраняются как исходный код прежней архитектуры и не импортируются новым Core.

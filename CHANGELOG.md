# Changelog

В этом файле фиксируются все значимые изменения на уровне репозитория.

Формат основан на принципах Keep a Changelog, а до введения версии допускает календарные или milestone-ориентированные записи.

## Unreleased

### Added

- Начальная документация репозитория для Phase 1
- Архитектурные правила для разделенных сервисов и контейнеров
- Правила командной разработки и AI workflow
- Базовые указания по безопасности и deployment
- GitHub templates для задач и pull requests
- Начальный каркас каталогов `apps`, `packages`, `deploy`, `docs` и `tests`
- Минимальный containerized development skeleton для `core-api`, `subscriptions-api`, `telegram-bot`, `provisioner`, `postgres`, `redis` и `nginx`
- Health endpoints и базовые integration tests
- Минимальные internal HTTP clients и DTO для связи `telegram-bot -> core-api`, `core-api -> subscriptions-api` и `provisioner -> subscriptions-api`
- Internal endpoint `core-api /internal/check-subscriptions` и `subscriptions-api /internal/ping`
- Тесты для mocked internal clients и e2e-проверка internal route через `nginx`
- Начальный PostgreSQL foundation на SQLAlchemy 2.x и Alembic
- ORM models, repositories и initial migration для Phase 1 shared database с logical ownership

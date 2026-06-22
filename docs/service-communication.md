# Взаимодействие сервисов

## Принципы

- Сервисы общаются через явные internal URLs.
- Публичная маршрутизация отделена от внутренней.
- Внутреннее взаимодействие должно конфигурироваться через окружение.
- Нельзя полагаться на захардкоженные IP-адреса или production domains.

## Утвержденные внутренние ссылки

Пример конфигурации:

```text
CORE_API_INTERNAL_URL=http://core-api:8000
SUBSCRIPTIONS_API_INTERNAL_URL=http://subscriptions-api:8001
```

Остальные сервисы должны следовать тому же подходу.

## Публичная выдача подписок

В Phase 1 только Subscriptions API имеет право отдавать subscription links.

Обязательный путь:

```text
GET /sub/{token}
```

Ожидается, что Nginx будет маршрутизировать `/sub/*` в `subscriptions-api`, но сама routing-реализация намеренно отложена.

Для текущего dev skeleton через Nginx уже доступны минимальные health-маршруты:

- `/api/health` -> `core-api`
- `/subscriptions/health` -> `subscriptions-api`
- `/api/internal/check-subscriptions` -> `core-api`, который дальше вызывает `subscriptions-api`

## Ожидаемые связи

- Telegram Bot -> Core API
- Core API -> Subscriptions API
- Provisioner -> Subscriptions API
- Provisioner -> external VPN node APIs
- Nginx -> Core API для публичного API-трафика
- Nginx -> Subscriptions API для публичных subscription requests

На текущем этапе эти связи минимально подтверждаются так:

- `telegram-bot` при старте делает internal health-check в `core-api`
- `core-api` отдает `/internal/check-subscriptions` и внутри вызывает `subscriptions-api`
- `provisioner` при старте делает internal ping в `subscriptions-api`

## Запрещенные связи

- Telegram Bot -> PostgreSQL напрямую
- Telegram Bot -> VPN node control APIs напрямую для бизнес-процессов
- Core API -> выдача subscription output напрямую наружу
- VPN traffic через Core API, Subscriptions API или Telegram Bot
- Захардкоженные service IPs в коде

## Contracts и adapters

Интеграции между сервисами должны быть завернуты в clients или adapters и по возможности опираться на shared contracts.

Рекомендуемые места:

- `packages/contracts` для request/response contracts
- `packages/common` для shared config и error primitives
- `apps/*/adapters` или `apps/*/clients` для конкретных интеграций

Для текущего skeleton используются:

- `packages/common/http.py` для shared HTTP client utilities
- `packages/contracts/health.py` для health DTO
- `packages/contracts/internal.py` для internal response DTO

## Правила надежности

- Calls, связанные с payments, должны быть idempotent.
- Calls, связанные с provisioning, должны быть idempotent.
- Retry-поведение не должно создавать duplicate subscriptions или duplicate node clients.
- Timeouts и failures должны обрабатываться явно, когда начнется реализация.

Текущие internal clients уже используют:

- `httpx`
- явный timeout из `INTERNAL_HTTP_TIMEOUT_SECONDS`
- безопасную ошибку вида `subscriptions-api unavailable` без утечки внутренней инфраструктурной детали

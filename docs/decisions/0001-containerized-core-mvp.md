# ADR 0001: Containerized Phase 1 Service Split

## Статус

Accepted

## Контекст

BALAGAN Phase 1 требует переносимой MVP-архитектуры с четкими service boundaries и без скрытого монолитного поведения. Ранее оставалась неоднозначность: должна ли subscription-логика жить внутри Core API или в отдельном сервисе.

## Решение

Phase 1 использует отдельные контейнеры для:

- Core API
- Subscriptions API
- Telegram Bot
- Provisioner
- PostgreSQL
- Redis
- Nginx

Subscriptions не реализуются как простой модуль внутри Core API. Они реализуются как отдельный сервис с именем `subscriptions-api`.

Subscriptions API обслуживает:

```text
GET /sub/{token}
```

Core API и Subscriptions API взаимодействуют по внутреннему HTTP через URLs из переменных окружения, например:

```text
CORE_API_INTERNAL_URL=http://core-api:8000
SUBSCRIPTIONS_API_INTERNAL_URL=http://subscriptions-api:8001
```

RU Hub исключен из Phase 1, пока он не будет явно запрошен.

## Последствия

Плюсы:

- Четкое разделение ответственности
- Более чистое разделение payment- и subscription-concerns
- Лучшая переносимость
- Проще масштабировать и развивать deployment независимо
- Ниже риск смешения VPN delivery concerns с Core API

Компромиссы:

- Больше межсервисных contracts
- Больше deployment wiring, чем в монолите
- Позже потребуется более явное integration testing

## Ограничения

- Нельзя хардкодить service IPs или domains
- Payment processing должен быть idempotent
- Provisioning должен быть idempotent
- VPN-трафик не должен идти через application services
- Telegram Bot не должен получать direct persistence logic

# Архитектура

## Назначение

Этот документ фиксирует утвержденную архитектуру BALAGAN для Phase 1.

## Сервисные границы Phase 1

BALAGAN Phase 1 строится как набор отдельных сервисов в отдельных контейнерах:

- Core API
- Subscriptions API
- Telegram Bot
- Provisioner
- PostgreSQL
- Redis
- Nginx

RU Hub не входит в Phase 1 и не должен добавляться без явного запроса.

## Обязательные правила

1. Core API и Subscriptions API — отдельные сервисы.
2. Telegram Bot — отдельный сервис.
3. Provisioner — отдельный сервис.
4. Каждый основной компонент должен запускаться в собственном контейнере.
5. VPN-трафик не должен проходить через Core API, Subscriptions API или Telegram Bot.
6. Subscriptions API обслуживает `GET /sub/{token}`.
7. Core API отвечает за users, payments, balance, plans, referrals, payment_events и audit_logs.
8. Subscriptions API отвечает за subscriptions, tokens, active profiles, subscription output, vpn_nodes, vpn_clients и provisioning_jobs.
9. Provisioner отвечает за создание, обновление и отключение VPN-клиентов на нодах.
10. Сервисы общаются через internal URLs.
11. Все service URLs должны конфигурироваться через переменные окружения.
12. Нельзя хардкодить IP-адреса или production domains.
13. Система должна быть переносимой на другой сервер.
14. Payments должны быть idempotent.
15. Provisioning должен быть idempotent.
16. RU Hub не должен реализовываться в Phase 1 без явного запроса.
17. `README.md` и вся документация для команды должны быть на русском языке.

## Плоскости системы

### Control plane

Отвечает за orchestration и бизнес-процессы:

- user state
- payment lifecycle
- balance и plans
- referrals
- activation subscriptions
- provisioning requests
- Telegram interactions

### Data plane

Отвечает за VPN-трафик между клиентскими приложениями и VPN-нодами.

Ключевое правило:

- VPN-трафик никогда не проходит через Core API, Subscriptions API или Telegram Bot.

## Ответственность сервисов

### Core API

Отвечает за:

- users
- payments
- balance
- plans
- referrals
- payment_events
- audit_logs
- координацию с Subscriptions API после успешных payment events

Не отвечает за:

- публичную выдачу subscription output
- lifecycle VPN-клиентов на нодах

### Subscriptions API

Отвечает за:

- subscription records
- subscription tokens
- active profile aggregation
- subscription output generation
- vpn_nodes
- vpn_clients
- provisioning_jobs
- публичную выдачу по `GET /sub/{token}`

Не отвечает за:

- payment processing
- user balance и referrals

### Telegram Bot

Отвечает за:

- Telegram commands
- callbacks
- user-facing message flows

Bot handlers должны вызывать service clients и не должны содержать business logic.

Telegram Bot не должен получать direct PostgreSQL access.

### Provisioner

Отвечает за:

- создание VPN-клиентов
- обновление VPN-клиентов
- отключение VPN-клиентов
- retry обработки временных ошибок на нодах

Provisioning-операции должны быть idempotent.

Provisioner может обращаться только к provisioning-related tables.

## Внутреннее взаимодействие сервисов

Service-to-service communication использует внутренний HTTP и URLs из переменных окружения.

Пример:

```text
CORE_API_INTERNAL_URL=http://core-api:8000
SUBSCRIPTIONS_API_INTERNAL_URL=http://subscriptions-api:8001
```

Ни один сервис не должен предполагать фиксированные IP-адреса или конкретный production domain.

## Database Foundation

В Phase 1 допускается общий PostgreSQL instance, но сервисы обязаны соблюдать logical ownership таблиц.

Core API владеет таблицами:

- `users`
- `plans`
- `payments`
- `payment_events`
- `audit_logs`

Subscriptions API владеет таблицами:

- `subscriptions`
- `subscription_tokens`
- `vpn_nodes`
- `vpn_clients`
- `provisioning_jobs`

Правила:

- Общая БД не отменяет service boundaries.
- Business rules остаются внутри соответствующих сервисов.
- Database access должен идти через repositories.
- Изменения схемы должны проходить через Alembic migrations.
- Telegram Bot не должен получать direct PostgreSQL access.

## Стиль проектирования

Требуются OOP-подход и layered architecture там, где это применимо.

Ожидаемая структура сервиса:

```text
api / handlers
services
repositories
domain
adapters / clients
```

Правила слоев:

- `api` или `handlers`: разбор транспорта, базовая валидация, формирование ответа
- `services`: use cases и orchestration
- `repositories`: доступ к данным
- `domain`: entities, value objects, policies, invariants
- `adapters` или `clients`: внешние системы и внутренние интеграции

## Переносимость

Система должна переноситься на другой сервер за счет изменения окружения и deployment-конфигурации, а не переписывания кода.

Обязательные правила переносимости:

- все URLs приходят из переменных окружения
- нельзя хардкодить IP-адреса
- нельзя хардкодить production domains
- нельзя зависеть от machine-specific paths
- runtime-зависимости должны быть container-friendly
- topology сервисов должна воспроизводиться на другом хосте

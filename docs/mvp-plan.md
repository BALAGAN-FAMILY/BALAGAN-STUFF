# MVP Plan

## Цель

Собрать Phase 1 MVP для BALAGAN с четко разделенными сервисами, внутренним HTTP-взаимодействием и документированным путем к реализации.

## Что входит в Phase 1

- Core API как отдельный сервис
- Subscriptions API как отдельный сервис
- Telegram Bot как отдельный сервис
- Provisioner как отдельный сервис
- PostgreSQL
- Redis
- Nginx
- внутреннее взаимодействие сервисов
- публичный subscription route, обслуживаемый Subscriptions API
- конфигурация через environment variables
- дизайн с учетом idempotent payments и provisioning

## Что не входит в Phase 1

- RU Hub
- монолитная subscription-логика внутри Core API
- Kubernetes
- multi-region deployment
- реальные production credentials в репозитории

## Последовательность поставки

1. Каркас репозитория и документация.
2. Shared packages и skeleton-конфигурация.
3. Skeleton для Core API.
4. Skeleton для Subscriptions API.
5. Skeleton для Telegram Bot.
6. Skeleton для Provisioner.
7. Локальная orchestration-схема для разработки.
8. Настройка storage и migrations.
9. Реализация payment flow.
10. Реализация subscription activation flow.
11. Реализация provisioning workflow.
12. End-to-end проверка.

## Условия завершения этапа scaffolding

- Документы по архитектуре утверждены.
- Границы сервисов однозначны.
- Workflow команды задокументирован.
- Placeholder-конфигурация описана.
- Review templates добавлены.
- В документации не осталось скрытых предположений про RU Hub.

## Основные риски

- Случайное смешение Subscriptions API и Core API.
- Скрытая связность через shared database shortcuts.
- Захардкоженные deployment-допущения.
- Отсутствие idempotency в payments или provisioning.
- Перетекание business logic в handlers.

## Контрольные меры

- ADR для архитектурных решений.
- PR template с секциями для testing и risks.
- Обязательное обновление документации при изменении границ или contracts.
- Политика конфигурации только через environment variables.

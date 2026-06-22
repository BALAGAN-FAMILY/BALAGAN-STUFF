# Security

## Базовые принципы

- Никаких secrets в Git
- Минимально необходимая экспозиция внутренних сервисов
- Явные service boundaries
- Idempotent-обработка для сценариев с возможными повторами
- Переносимая конфигурация с секретами вне репозитория

## Правила репозитория

Никогда не коммитить:

- `.env`
- real tokens
- API keys
- private keys
- certificates
- production passwords
- real webhook secrets
- real user data

`.env.example` используется только для placeholders.

## Правила service boundaries

- Core API, Subscriptions API, Telegram Bot и Provisioner должны оставаться отдельными сервисами.
- Internal URLs должны конфигурироваться.
- Публичная выдача подписок принадлежит только Subscriptions API.
- VPN-трафик не должен проходить через application services.

## Правила для payments

- Payment processing должен быть idempotent.
- Повторные webhook events не должны применять эффекты дважды.
- Подписи провайдера или эквивалентная проверка подлинности должны проверяться на этапе реализации.
- Raw payloads провайдера не должны утекать в логи с чувствительными данными.

## Правила для provisioning

- Provisioning operations должны быть idempotent.
- Credentials для нод должны храниться вне Git.
- Retry-механизм не должен создавать duplicate clients.
- Логи ошибок должны содержать полезный operational context без утечки секретов.

## Правила deployment-безопасности

- Нельзя хардкодить production domains или IP-адреса.
- Нужно использовать environment variables или secret manager.
- Экспозиция сервисов должна ограничиваться необходимым минимумом.
- Публичная маршрутизация должна быть отделена от внутреннего взаимодействия сервисов.

## Правило обновления документации

Если изменение затрагивает security assumptions, этот файл и связанные архитектурные документы должны обновляться в том же PR.

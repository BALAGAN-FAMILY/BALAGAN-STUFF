# Правила для агентов BALAGAN

## Область текущего этапа

Репозиторий находится на этапе Phase 1 planning и scaffolding.

Разрешено:

- документация;
- workflow setup;
- структура репозитория;
- архитектурные решения;
- пустой каркас каталогов.

Запрещено без отдельного запроса:

- business logic;
- FastAPI endpoints;
- database models;
- реализация Docker Compose;
- реализация RU Hub;
- production credentials.

## Архитектурные правила Phase 1

1. Core API и Subscriptions API — отдельные сервисы.
2. Telegram Bot — отдельный сервис.
3. Provisioner — отдельный сервис.
4. Каждый основной компонент должен запускаться в отдельном контейнере.
5. VPN-трафик не должен проходить через Core API, Subscriptions API или Telegram Bot.
6. Subscriptions API обслуживает `GET /sub/{token}`.
7. Core API отвечает за users, payments, balance, plans и referrals.
8. Subscriptions API отвечает за subscriptions, tokens, active profiles и subscription output.
9. Provisioner отвечает за создание, обновление и отключение VPN-клиентов на нодах.
10. Сервисы взаимодействуют через internal URLs.
11. Все service URLs должны задаваться через переменные окружения.
12. Нельзя хардкодить IP-адреса или production domains.
13. Система должна быть переносимой на другой сервер.
14. Payments должны быть idempotent.
15. Provisioning должен быть idempotent.
16. RU Hub не должен реализовываться в Phase 1 без явного запроса.
17. `README.md` и вся документация для команды должны быть на русском языке.

## Правила проектирования

- Использовать object-oriented design.
- Использовать layered architecture там, где это применимо:
  - `api` или `handlers`
  - `services`
  - `repositories`
  - `domain`
  - `adapters` или `clients`
- Transport concerns не должны содержать business logic.
- Persistence concerns не должны попадать в handlers.
- Интеграции должны быть инкапсулированы через adapters или clients.
- Shared contracts хранятся в `packages/contracts`.
- Shared configuration, errors и utilities хранятся в `packages/common`.

## Правила workflow

- Нельзя пушить напрямую в `main`.
- Любое изменение должно начинаться с задачи, issue или письменного запроса.
- Нужно использовать short-lived branches.
- Нужно использовать Conventional Commits.
- Документацию нужно обновлять при изменении архитектуры или поведения.
- `CHANGELOG.md` должен обновляться для значимых изменений репозитория.

Именование веток:

- `feature/<ticket>-short-name`
- `fix/<ticket>-short-name`
- `infra/<ticket>-short-name`
- `docs/<ticket>-short-name`
- `chore/<ticket>-short-name`

Примеры commit messages:

- `docs: add phase 1 architecture documents`
- `infra: scaffold repository structure`
- `feat: add core api payment service`

## Правила для Pull Requests

Каждый pull request должен явно объяснять:

- что изменилось;
- почему это изменилось;
- как это проверить;
- какие есть риски;
- какие follow-up tasks остаются.

Архитектурные изменения нельзя мержить без обновления релевантной документации и ADR.

## Правила безопасности

Никогда не коммитить:

- `.env`
- real API tokens
- bot tokens
- payment credentials
- private keys
- certificates
- database dumps с реальными данными
- приватные production domains

`.env.example` используется только для placeholders.

## Правила для AI-агентов

AI-агенты обязаны:

- читать `README.md` и релевантные документы перед структурными изменениями;
- строго соблюдать архитектурные правила Phase 1;
- избегать спекулятивной реализации;
- держать изменения прозрачными и reviewable;
- явно фиксировать assumptions в PR или task notes.

AI-агентам запрещено:

- придумывать скрытые сервисы;
- сливать Subscriptions API обратно в Core API;
- добавлять RU Hub в Phase 1;
- хардкодить deployment details;
- пропускать проверки и validation, когда начнется code work.

## Ожидания по тестированию

Для текущего этапа scaffolding:

- проверить структуру репозитория;
- проверить полноту документации;
- проверить templates и environment placeholders.

Для последующих code changes:

- добавлять automated tests вместе с изменением поведения;
- отдельно покрывать idempotent-пути в payments и provisioning;
- документировать manual test steps, если automation еще неполная.

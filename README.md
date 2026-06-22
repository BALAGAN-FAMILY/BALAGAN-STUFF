# BALAGAN

BALAGAN — платформа для VPN-подписок, построенная как набор отдельных сервисов для Phase 1. На текущем этапе репозиторий содержит документацию, правила работы команды и начальный каркас проекта. Прикладная логика пока не реализована.

## Сервисы Phase 1

- Core API
- Subscriptions API
- Telegram Bot
- Provisioner
- PostgreSQL
- Redis
- Nginx

RU Hub явно не входит в Phase 1 и не должен добавляться без отдельного запроса.

## Кратко об архитектуре

- Core API и Subscriptions API — отдельные сервисы и отдельные контейнеры.
- Telegram Bot — отдельный сервис и отдельный контейнер.
- Provisioner — отдельный сервис и отдельный контейнер.
- VPN-трафик не должен проходить через Core API, Subscriptions API или Telegram Bot.
- Subscriptions API отдает публичные subscription links по пути `GET /sub/{token}`.
- Core API и Subscriptions API взаимодействуют по внутреннему HTTP.
- Все URL сервисов задаются через переменные окружения и не должны быть захардкожены.

Пример внутренних URL:

```text
CORE_API_INTERNAL_URL=http://core-api:8000
SUBSCRIPTIONS_API_INTERNAL_URL=http://subscriptions-api:8001
```

## Структура репозитория

```text
BALAGAN/
├── apps/
│   ├── core_api/
│   ├── subscriptions_api/
│   ├── telegram_bot/
│   └── provisioner/
├── packages/
│   ├── common/
│   ├── db/
│   ├── contracts/
│   ├── payments/
│   ├── xray_client/
│   └── sub_builder/
├── deploy/
│   ├── core-server/
│   └── node-server/
├── docs/
│   ├── architecture.md
│   ├── mvp-plan.md
│   ├── service-communication.md
│   ├── development-workflow.md
│   ├── ai-workflow.md
│   ├── deployment.md
│   ├── security.md
│   └── decisions/
├── tests/
├── .github/
├── AGENTS.md
├── CHANGELOG.md
├── Makefile
├── docker-compose.dev.yml
├── .env.example
└── README.md
```

## Ответственность сервисов

### Core API

Отвечает за:

- users
- payments
- balance
- plans
- referrals

Core API не должен владеть subscription output и не должен раздавать subscription links.

### Subscriptions API

Отвечает за:

- subscriptions
- tokens
- active profiles
- subscription output
- `GET /sub/{token}`

### Telegram Bot

Отвечает за взаимодействие с пользователем в Telegram и общается с Core API через service clients.

### Provisioner

Отвечает за idempotent-операции создания, обновления и отключения VPN-клиентов на нодах.

## Правила проектирования

Каждый сервис должен использовать объектно-ориентированный и layered подход там, где это применимо:

```text
api / handlers
services
repositories
domain
adapters / clients
```

Правила:

- handlers разбирают вход и формируют выход;
- services оркестрируют use cases;
- repositories работают с данными;
- domain содержит основные сущности и правила;
- adapters и clients инкапсулируют внешние и внутренние интеграции.

## Workflow

- Вся работа идет через ветки и pull requests.
- Используются Conventional Commits.
- Документация обновляется вместе с архитектурными изменениями.
- История решений и прогресс должны быть прозрачными.

См. также:

- [AGENTS.md](AGENTS.md)
- [docs/architecture.md](docs/architecture.md)
- [docs/service-communication.md](docs/service-communication.md)
- [docs/development-workflow.md](docs/development-workflow.md)
- [docs/ai-workflow.md](docs/ai-workflow.md)

## Язык документации

`README.md` и вся документация для команды должны вестись на русском языке. Английский сохраняется только для code names, имен каталогов, классов, API paths, переменных окружения и commit messages.

## Текущий статус

В репозитории есть минимальный containerized development skeleton без business logic:

- `core-api` — FastAPI-приложение с `GET /health`;
- `subscriptions-api` — FastAPI-приложение с `GET /health`;
- `telegram-bot` — отдельный контейнер с placeholder startup loop;
- `provisioner` — отдельный контейнер с placeholder startup loop;
- `postgres`, `redis` и `nginx` — сервисы для локального dev-окружения.

Реальные payments, subscriptions, Telegram flows, provisioning logic, Xray/3x-ui integration и RU Hub пока не реализованы.

## Локальные команды

```bash
make install
make lint
make test
make dev
```

# BALAGAN

BALAGAN — VPN-сервис на базе VLESS + Reality. Telegram-бот, автоматическое управление
подписками, поддержка нескольких VPN-нод в разных геолокациях.

Проект строится с нуля. Рабочий язык документации — русский.

Репозиторий публичный. Создавайте рабочую ветку от актуальной `main` и открывайте
pull request. Для слияния требуется завершённое ревью Codex последнего коммита
без открытых замечаний. Если ревью не запустилось, участник с доступом к Codex
может написать `@codex review` в PR. [Как проверить статус ревью](docs/ci-cd.md#обязательное-ревью-codex)

После слияния в `main` GitHub Actions запускает CI и при успехе публикует
образы в GHCR. Развёртывание на серверах выполняется отдельно. Эксплуатационное состояние и отдельные
deployment overrides описаны в [docs/current-state.md](docs/current-state.md).

Консолидация `main`, архив старых веток и границы восстановления описаны в
[Git и восстановление](docs/git-and-recovery.md). Развёртывание всего проекта
с нуля отдельно не проверялось. В примерах используйте вымышленные реквизиты.

Повторная доставка команд защищена per-user/per-inbound revision fencing:
устаревшая команда не отменяет более новое состояние, а её поздний результат
не перезаписывает assignments и configs в Core. См. [ADR 0026](docs/adr/0026-monotonic-command-fencing.md).

Core и Billing используют раздельные ограниченные роли PostgreSQL. Перед стартом
релиза миграции выполняются отдельными maintenance jobs, не внутри HTTP runtime.
Подготовка секретов, права и откат: [A03](docs/database-role-isolation.md).

> **Текущий MVP baseline:** control plane переводится на один Node Agent на
> каждой ноде, node-initiated WSS и PostgreSQL transactional outbox. Существующий
> direct-to-3x-ui Provisioner является legacy-материалом для миграции. См.
> [приоритетный план](docs/mvp-baseline-and-codex-plan.md) и
> [ADR 0006](docs/adr/0006-mvp-control-plane.md).

Family-бот работает отдельным контейнером. В текущем коде администратор видит
и отзывает только свои семейные подписки; для обновления существующего
развёртывания нужны миграция Core 0015 и назначение владельца старым записям.
См. [Family Bot](core/family-bot/README.md) и
[ADR 0022](docs/adr/0022-family-owner-isolation.md).

---

Отдельная финансовая выгрузка `core/finance-exporter` установлена на ядре:
Billing и ЮKassa → Google Sheets. Она не изменяет данные Billing и работает
независимо от продажи и выдачи подписок.
См. [финансовую выгрузку](docs/finance-export.md) и ADR 0026.

## Архитектура

Система разделена на два слоя:

- **Core Server** — управляет бизнес-логикой, хранит данные, оркестрирует ноды.
- **VPN-ноды** — отдельные VPS в разных геолокациях, полностью независимы.

Подробнее: [docs/architecture.md](docs/architecture.md)

---

## Структура репозитория

```text
BALAGAN-STUFF/
├── core/             ← FastAPI Core MVP и PostgreSQL migrations
├── nodes/            ← Node Agent, legacy vpn-agent и безопасный Ansible
├── backend/          ← FastAPI: API, бизнес-логика, Source of Truth
├── provisioner/      ← прежний worker; исходный материал для миграции
├── contracts/        ← executable Core–Node/descriptor contracts этапа 0
├── release/          ← release manifest schema и synthetic example
├── tests/e2e/        ← lifecycle, restart, partial failure и 2k load tests
├── telegram_bot/     ← пользовательский интерфейс (aiogram)
├── sub_hub/          ← выдача subscription-ссылок (VLESS URI)
├── infra/            ← Nginx, PostgreSQL init.sql
├── docs/             ← вся документация
│   ├── adr/          ← Architecture Decision Records
│   └── archive/      ← исторические документы
├── scripts/          ← локальные операционные скрипты
├── docker-compose.yml ← legacy compose до отдельной миграции
└── README.md
```

---

## Документация

| Документ | Содержание |
| --- | --- |
| [docs/architecture.md](docs/architecture.md) | Общая архитектура системы |
| [docs/backend.md](docs/backend.md) | Backend: структура, API, слои |
| [docs/database.md](docs/database.md) | PostgreSQL: схема, таблицы, индексы |
| [docs/provisioner.md](docs/provisioner.md) | Provisioner: worker, reconciler, Xray Client |
| [docs/subscription.md](docs/subscription.md) | Subscription Hub: VLESS URI |
| [docs/vpn.md](docs/vpn.md) | VPN-ноды: протокол, 3x-ui, добавление нод |
| [docs/payments.md](docs/payments.md) | Платёжная система: Robokassa |
| [docs/deployment.md](docs/deployment.md) | Развёртывание: Docker Compose, окружение |
| [docs/roadmap.md](docs/roadmap.md) | Roadmap и этапы реализации |
| [MVP baseline](docs/mvp-baseline-and-codex-plan.md) | Приоритетные решения и последовательность этапов |
| [Текущее состояние](docs/current-state.md) | Что реально развёрнуто, как взаимодействует и проверяется |
| [Telegram и Billing](docs/commerce-and-telegram.md) | Автономная оплата, provisioning и выдача подписки |
| [Production readiness](docs/production-readiness.md) | Обязательные внешние проверки перед production |
| [Production gates этапа 4](docs/production-gates.md) | Выполненные canary-проверки и оставшиеся production gates |
| [GitHub Actions](docs/ci-cd.md) | CI, обязательное ревью Codex и автоматическая публикация образов в GHCR |

### Architecture Decision Records

| ADR | Решение |
| --- | --- |
| [ADR 0001](docs/adr/0001-core-server.md) | Архитектура Core Server |
| [ADR 0002](docs/adr/0002-source-of-truth.md) | Backend + PostgreSQL как Source of Truth |
| [ADR 0003](docs/adr/0003-provisioner.md) | Прежний Provisioner (заменён ADR 0006) |
| [ADR 0004](docs/adr/0004-node-architecture.md) | Независимость VPN-нод (частично заменён) |
| [ADR 0005](docs/adr/0005-project-structure.md) | Структура репозитория |
| [ADR 0006](docs/adr/0006-mvp-control-plane.md) | Node Agent, WSS/HTTPS, outbox и legacy adapter |

---

## Локальная проверка нового runtime path

```bash
python3.12 -m venv .venv
.venv/bin/pip install -e './core/control-plane[dev]'
.venv/bin/pip install -e './nodes/node-agent[dev]'
.venv/bin/pip install -e './nodes/vpn-agent[dev]'
.venv/bin/pytest core/control-plane/tests
.venv/bin/pytest nodes/node-agent/tests
.venv/bin/pytest nodes/vpn-agent/tests nodes/ansible/tests
.venv/bin/pytest tests/e2e --durations=10
```

Это не deployment. Реальные серверы используются только после отдельного
подтверждения и прохождения [production gates](docs/production-gates.md).

---

## Правила безопасности

Нельзя коммитить:

- реальные `.env` файлы;
- секреты, токены, пароли;
- production-конфиги серверов и нод;
- приватные ключи (`.pem`, `.key`);
- дампы баз данных и бэкапы.

Ротация VPS проверяет тестовую identity через действующий Core: mTLS WSS,
capabilities и read-only node.probe обязательны перед выдачей ссылки, вместе
с двумя тестами выхода через Helsinki. См. [описание ротации](docs/node-rotation.md)
и [ADR 0036](docs/adr/0036-rotation-core-readiness.md).

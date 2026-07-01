# BALAGAN

BALAGAN — VPN-сервис на базе VLESS + Reality. Telegram-бот, автоматическое управление
подписками, поддержка нескольких VPN-нод в разных геолокациях.

Проект строится с нуля. Рабочий язык документации — русский.

---

## Архитектура

Система разделена на два слоя:

- **Core Server** — управляет бизнес-логикой, хранит данные, оркестрирует ноды.
- **VPN-ноды** — отдельные VPS в разных геолокациях, полностью независимы.

Подробнее: [docs/architecture.md](docs/architecture.md)

---

## Структура репозитория

```
BALAGAN-STUFF/
├── backend/          ← FastAPI: API, бизнес-логика, Source of Truth
├── provisioner/      ← фоновый worker, управляет VPN-нодами
├── telegram_bot/     ← пользовательский интерфейс (aiogram)
├── sub_hub/          ← выдача subscription-ссылок (VLESS URI)
├── infra/            ← Nginx, PostgreSQL init.sql
├── docs/             ← вся документация
│   ├── adr/          ← Architecture Decision Records
│   └── archive/      ← исторические документы
├── scripts/          ← bash-скрипты операций
├── docker-compose.yml
├── docker-compose.dev.yml
├── Makefile
├── .env.example
└── README.md
```

---

## Документация

| Документ | Содержание |
|---|---|
| [docs/architecture.md](docs/architecture.md) | Общая архитектура системы |
| [docs/backend.md](docs/backend.md) | Backend: структура, API, слои |
| [docs/database.md](docs/database.md) | PostgreSQL: схема, таблицы, индексы |
| [docs/provisioner.md](docs/provisioner.md) | Provisioner: worker, reconciler, Xray Client |
| [docs/subscription.md](docs/subscription.md) | Subscription Hub: VLESS URI |
| [docs/vpn.md](docs/vpn.md) | VPN-ноды: протокол, 3x-ui, добавление нод |
| [docs/payments.md](docs/payments.md) | Платёжная система: Robokassa |
| [docs/deployment.md](docs/deployment.md) | Развёртывание: Docker Compose, окружение |
| [docs/roadmap.md](docs/roadmap.md) | Roadmap и этапы реализации |

### Architecture Decision Records

| ADR | Решение |
|---|---|
| [ADR 0001](docs/adr/0001-core-server.md) | Архитектура Core Server |
| [ADR 0002](docs/adr/0002-source-of-truth.md) | Backend + PostgreSQL как Source of Truth |
| [ADR 0003](docs/adr/0003-provisioner.md) | Provisioner как отдельный сервис |
| [ADR 0004](docs/adr/0004-node-architecture.md) | Независимость VPN-нод |
| [ADR 0005](docs/adr/0005-project-structure.md) | Структура репозитория |

---

## Быстрый старт

```bash
# 1. Клонировать репозиторий
git clone git@github.com:Tim2la/BALAGAN-STUFF.git
cd BALAGAN-STUFF

# 2. Создать .env из примера
cp .env.example .env
# Заполнить значения в .env

# 3. Запустить
docker compose up -d

# 4. Применить миграции
docker compose exec backend alembic upgrade head
```

Подробнее: [docs/deployment.md](docs/deployment.md)

---

## Правила безопасности

Нельзя коммитить:

- реальные `.env` файлы;
- секреты, токены, пароли;
- production-конфиги серверов и нод;
- приватные ключи (`.pem`, `.key`);
- дампы баз данных и бэкапы.

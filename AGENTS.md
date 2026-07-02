# AGENTS.md — Руководство для AI-ассистентов

Этот документ позволяет любому AI-ассистенту (Claude, ChatGPT и др.)
быстро понять проект BALAGAN и продолжить разработку без дополнительного
контекста. Читай его полностью перед любыми действиями с кодом.

---

## Что такое BALAGAN

VPN-сервис с Telegram-ботом. Пользователи покупают подписки, получают
VLESS + Reality конфигурацию и подключаются к VPN-нодам в разных странах.

Проект строится **полностью с нуля**. Никакого legacy-кода.

---

## Текущий статус проекта (Июль 2026)

**Что реализовано и работает (локально через docker-compose):**
- **Backend** (FastAPI, SQLAlchemy 2.x async, Alembic): все API эндпоинты, планы, подписки, платежи, токены, admin API
- **PostgreSQL 16**: все 10 таблиц, миграция `0001_initial` применена
- **Subscription Hub** (Sub Hub): `GET /sub/{token}` → base64-encoded VLESS URI bundle, `GET /sub/{token}/qr`, `/healthz`
- **Telegram Bot** (aiogram 3.x): `/start`, главное меню, тарифы, оплата, Мой VPN, инструкции, поддержка, FAQ, admin-команды
- **Provisioner**: воркер + reconciler, интеграция с 3x-ui (XrayClient)
- **docker-compose.yml**: все 5 сервисов (postgres, backend, sub_hub, telegram_bot, provisioner)
- **Тесты**: 44 теста telegram_bot, 23 теста sub_hub, 60 тестов backend — все зелёные

**Что НЕ работает (баг к исправлению):**
- **Admin API (`/api/v1/admin/*`)**: возвращает 403 "invalid admin key" несмотря на корректный ключ.
  - Причина: `lru_cache` в `get_settings()` кеширует Settings при первом вызове в тестах/startup.
    Docker Compose читает значения env vars из shell-окружения, а не из `.env`-файла,
    если в shell уже есть переменные от `backend/.env`.
  - **Как исправить:** Запускать через `docker compose --env-file .env up` (а не просто `docker compose up`).
    Проверить: `docker compose --env-file .env exec backend env | grep ADMIN_API_KEY`
    должно вернуть `ADMIN_API_KEY=balaganadmin2026`.
    Также можно убрать `lru_cache` с `get_settings()` → `functools.cache` уже достаточен для prod.
  - Telegram Bot admin-команды (`/stats`, `/grant` и т.д.) пока недоступны из-за этого бага.

**Старая инфраструктура:**
- Старый бот (`vpn_bot` на сервере 185.74.46.72) — **остановлен** (`docker stop vpn_bot`)
- Старый sub hub (`balagan-sub`) — **остановлен** (`docker stop balagan-sub`)
- Тот сервер больше не используется в новой архитектуре

**Следующий шаг:** исправить Admin API, запустить provisioner с реальными данными нод, добавить ноды в БД.

---

## Архитектура системы

### Два слоя

```
CORE SERVER                          VPN-НОДЫ
──────────────────────────────────   ────────────────
Backend (FastAPI)                    Нода 1 (3x-ui + Xray)
PostgreSQL          ◄── Provisioner ──► Нода 2 (3x-ui + Xray)
Telegram Bot             управляет    Нода N (3x-ui + Xray)
Subscription Hub
```

### Компоненты и их роли

| Компонент | Роль | Порт |
|---|---|---|
| Backend | Source of Truth, API, платежи, подписки | 8000 (localhost) |
| PostgreSQL | Единственная БД | 5432 (localhost) |
| Provisioner | Управляет VPN-нодами, worker | — (нет HTTP) |
| Telegram Bot | UI для пользователей | — |
| Subscription Hub | Выдаёт VLESS URI по токену | 2097 |

### Принципы (нельзя нарушать)

1. **Backend — единственный Source of Truth.** Только Backend пишет в PostgreSQL.
2. **VPN-ноды полностью независимы.** Не знают друг о друге.
3. **VPN-трафик никогда не проходит через Core Server.**
4. **Provisioner — единственный, кто общается с 3x-ui.**
5. **Reconciliation гарантирует eventual consistency** (PostgreSQL побеждает).
6. **Сервисы общаются только через HTTP API** — никаких shared Python imports между сервисами.

---

## Структура репозитория

```
BALAGAN-STUFF/
├── backend/              ← FastAPI (РЕАЛИЗОВАН)
│   ├── app/
│   │   ├── api/v1/       ← публичный API для бота (users, plans, subscriptions, tokens, payments)
│   │   ├── api/admin/    ← admin API (stats, grant, ban/unban) — X-Admin-Key auth
│   │   ├── api/internal/ ← internal API для Provisioner и Sub Hub
│   │   ├── api/webhooks/ ← Robokassa webhook
│   │   ├── services/     ← UserService, SubscriptionService, PaymentService, AdminService
│   │   ├── db/           ← SQLAlchemy models, repositories
│   │   ├── adapters/     ← Robokassa client
│   │   └── domain/       ← enums, events
│   ├── migrations/       ← Alembic: versions/0001_initial.py
│   └── tests/            ← 60 тестов (unit + integration)
├── provisioner/          ← background worker (РЕАЛИЗОВАН)
│   └── app/
│       ├── worker.py     ← обрабатывает pending jobs из Backend
│       ├── reconciler.py ← reconciliation 3x-ui ↔ PostgreSQL
│       └── xray_client/  ← HTTP клиент для 3x-ui
├── telegram_bot/         ← aiogram 3.x (РЕАЛИЗОВАН)
│   └── app/
│       ├── handlers/     ← start, menu, payment, subscription, admin
│       ├── middlewares/  ← RegisterUserMiddleware
│       ├── keyboards.py  ← reply + inline keyboards
│       └── backend_client.py ← HTTP клиент для Backend API
├── sub_hub/              ← Subscription Hub (РЕАЛИЗОВАН)
├── infra/
│   ├── nginx/            ← конфиг Nginx
│   └── postgres/         ← init.sql
├── docs/
│   ├── adr/              ← Architecture Decision Records (0001–0005)
│   ├── archive/          ← старые документы и legacy-данные
│   ├── architecture.md   ← полная схема системы
│   ├── backend.md        ← Backend: структура и API
│   ├── database.md       ← PostgreSQL: полная схема
│   ├── provisioner.md    ← Provisioner: worker и reconciler
│   ├── subscription.md   ← Subscription Hub
│   ├── vpn.md            ← VPN-ноды: протокол и 3x-ui
│   ├── payments.md       ← Robokassa интеграция
│   ├── deployment.md     ← развёртывание
│   └── roadmap.md        ← этапы реализации
├── scripts/              ← bash-скрипты (backup, health check)
├── .env.example
├── .gitignore
├── README.md
└── AGENTS.md             ← этот файл
```

---

## Правила написания кода

### Язык

- Документация: **русский язык**
- Код: Python (FastAPI, SQLAlchemy 2.x async, Alembic, aiogram 3.x)
- Комментарии в коде: только если причина неочевидна (не описывай ЧТО, объясняй ПОЧЕМУ)

### Стиль

- SQLAlchemy 2.x с `Mapped[]` и `mapped_column()`
- Async везде: `async def`, `AsyncSession`, `asyncpg`
- UUID как PK (не INTEGER): `id UUID PRIMARY KEY DEFAULT gen_random_uuid()`
- Деньги в копейках (INTEGER, не FLOAT)
- Слои: `api → services → repositories → models`
- Каждый слой знает только о следующем

### Запрещено

- Shared Python imports между сервисами (только HTTP)
- Прямые SQL-запросы в API-обработчиках (только через repositories)
- Backend не вызывает 3x-ui напрямую (только Provisioner)
- Хардкод IP, паролей, токенов в коде

---

## Правила работы с Git

### Ветки

- `main` — стабильный код, всегда рабочий
- Каждая задача — отдельная ветка от `main`

### Коммиты (Conventional Commits)

```
feat(backend): добавить endpoint GET /api/v1/users/{telegram_id}
fix(provisioner): исправить retry при 401 от 3x-ui
docs(adr): добавить ADR 0006 для выбора aiogram
refactor(backend): вынести payment logic в PaymentService
chore(infra): обновить docker-compose.yml
```

Формат: `тип(компонент): описание на русском`

### После каждого этапа работы

```
git status               # рабочее дерево чистое?
git diff --staged        # нет ли лишних файлов?
git add <конкретные файлы>
git commit -m "feat(...): ..."
git push origin main     # или рабочую ветку
```

Никогда не коммити: `.env`, пароли, ключи, дампы БД, `*.pyc`, `__pycache__/`

---

## Правила обновления документации

- Документация обновляется **вместе с кодом**, не после
- Новый API-эндпоинт → обновить `docs/backend.md`
- Изменение схемы БД → обновить `docs/database.md` + миграцию
- Архитектурное решение → создать новый ADR в `docs/adr/`
- README отражает текущее состояние проекта, не будущее

### ADR (Architecture Decision Records)

Каждое значимое архитектурное решение — отдельный ADR.

Формат: `docs/adr/NNNN-название.md`

Структура ADR:
```markdown
# ADR NNNN: Название решения
**Статус:** Принято / Отклонено / Заменено
**Дата:** Месяц Год
## Контекст
## Принятое решение
## Альтернативы
## Почему отклонены
## Последствия
```

---

## Порядок разработки нового компонента

**Обязательная последовательность:**

1. **Сначала архитектура** — опиши что будет делать компонент, какие API, какие зависимости
2. **Согласование** — пользователь подтверждает архитектуру
3. **Документация** — обновить или создать docs/*.md
4. **ADR** — если принято архитектурное решение
5. **Схема БД** — если нужны новые таблицы, сначала SQL, потом модели
6. **Только после согласования** — писать код

**Запрещено:** начинать писать код без утверждённой архитектуры.

---

## База данных

PostgreSQL 16. Доступна только на `127.0.0.1:5432`.

10 таблиц: `users`, `plans`, `subscriptions`, `payments`, `payment_events`,
`vpn_nodes`, `vpn_clients`, `subscription_tokens`, `provisioning_jobs`, `audit_log`.

Полная схема: `docs/database.md`

Миграции через Alembic. Путь: `backend/migrations/versions/`  
(НЕ внутри `backend/app/`)

---

## Критические особенности 3x-ui (для Provisioner)

- UUID клиента **ротируется** при каждом `update`. После update — читать новый UUID и обновлять PostgreSQL.
- Клиент идентифицируется по **email**, не UUID. Формат: `{user_id}@balagan.vpn`
- Аутентификация: GET `/` → CSRF → POST `/login`. Сессия 6 часов. Auto-reauth при 401/403/404.
- Без `access.log` в Xray — `limitIp` не работает.

---

## Чего нет и не должно быть

- Shared Python-пакетов между сервисами
- Redis (не предусмотрен в архитектуре)
- Kubernetes, serverless
- Marzban (использовался в старом проекте, не используется здесь)
- VPN-трафик через Core Server
- Pull model (ноды сами тянут конфигурацию)
- Конкретных IP-адресов нод или Core Server в коде/документации

---

## Где что искать

| Вопрос | Документ |
|---|---|
| Общая схема системы | `docs/architecture.md` |
| Почему такая структура? | `docs/adr/` |
| Схема PostgreSQL | `docs/database.md` |
| Backend API | `docs/backend.md` |
| Как работает Provisioner | `docs/provisioner.md` |
| VPN-ноды и 3x-ui | `docs/vpn.md` |
| Платежи Robokassa | `docs/payments.md` |
| Как деплоить | `docs/deployment.md` |
| Что делать дальше | `docs/roadmap.md` |
| Архив и legacy | `docs/archive/` |

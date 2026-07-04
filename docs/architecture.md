# Архитектура BALAGAN

## Обзор

BALAGAN — VPN-сервис с Telegram-ботом, автоматическим управлением подписками
и поддержкой нескольких VPN-нод в разных геолокациях.

Система разделена на два слоя:

- **Core Server** — управляет бизнес-логикой, хранит данные, оркестрирует ноды.
- **VPN-ноды** — принимают VPN-соединения пользователей, полностью независимы.

Production-статус на 2026-07-04:

- Foreign Core развёрнут из GitHub-репозитория `Tim2la/BALAGAN-STUFF`.
- Docker Compose из репозитория является единственным источником истины.
- PostgreSQL использует закреплённый production volume `balagan_postgres_data`.
- Первая VPN-нода `eu-nl-1` подключена и зарегистрирована в Backend.
- Production E2E проверен: Telegram Bot -> Backend -> Provisioner -> 3x-ui
  -> Xray -> Subscription Hub.

---

## Схема

```
┌─────────────────────────────────────────────────────────────────┐
│                        CORE SERVER                              │
│                                                                 │
│  ┌─────────────┐   ┌─────────────┐   ┌─────────────────────┐  │
│  │ Telegram    │   │  Sub Hub    │   │     Provisioner      │  │
│  │    Bot      │   │             │   │   (background        │  │
│  │             │   │             │   │    worker)           │  │
│  └──────┬──────┘   └──────┬──────┘   └──────────┬──────────┘  │
│         │                 │                       │             │
│         ▼                 ▼                       │             │
│  ┌──────────────────────────────────────────┐    │             │
│  │               BACKEND                    │    │             │
│  │            FastAPI                       │◄───┘             │
│  │   API v1 / Internal API / Webhooks       │                  │
│  └──────────────────┬───────────────────────┘                  │
│                     │                                           │
│                     ▼                                           │
│  ┌──────────────────────────────────────────┐                  │
│  │             PostgreSQL                   │                  │
│  │         Source of Truth                  │                  │
│  └──────────────────────────────────────────┘                  │
│                                                                 │
└─────────────────────────────────────────────────────────────────┘
           │ Provisioner управляет нодами
           ▼
    ┌──────────┐    ┌──────────┐         ┌──────────┐
    │  Нода 1  │    │  Нода 2  │   ...   │  Нода N  │
    │ 3x-ui    │    │ 3x-ui    │         │ 3x-ui    │
    │ + Xray   │    │ + Xray   │         │ + Xray   │
    └──────────┘    └──────────┘         └──────────┘
          ▲                ▲                   ▲
          │    VPN-трафик пользователей        │
          └────────────────────────────────────┘
```

---

## Компоненты Core Server

### Backend (FastAPI)

- Единственный Source of Truth.
- Обрабатывает платежи (Robokassa webhook).
- Управляет подписками и пользователями.
- Ставит задачи в очередь `provisioning_jobs` для Provisioner.
- Предоставляет internal API для Sub Hub и Provisioner.

Порт: `8000` (только localhost, через Nginx наружу).

### PostgreSQL

- Единственная база данных системы.
- Работает только на Core Server.
- Доступна только на `127.0.0.1:5432`.

### Provisioner

- Фоновый worker (не HTTP-сервер).
- Единственный компонент, который разговаривает с 3x-ui на нодах.
- Читает очередь `provisioning_jobs`, выполняет задачи, отчитывается.
- Делает reconciliation каждые 30 минут.
- При падении — при перезапуске обрабатывает накопленные задачи.
- Все операции с нодой выполняет только через официальный API 3x-ui.
- Прямое изменение SQLite базы 3x-ui не используется и не допускается.

### Telegram Bot

- Пользовательский интерфейс.
- Общается только с Backend API v1.
- Не имеет своей базы данных.
- Не знает о 3x-ui и VPN-нодах.

### Subscription Hub

- Обслуживает `GET /sub/<token>` — subscription-ссылки для клиентских приложений.
- Stateless: получает данные от Backend Internal API и строит VLESS URI.
- Не имеет своей базы данных.

---

## Принципы архитектуры

1. **Backend — единственный Source of Truth.**
   Только Backend пишет в PostgreSQL. Состояние нод — отражение PostgreSQL.

2. **VPN-ноды полностью независимы.**
   Ноды не знают друг о друге. Нода не содержит бизнес-логики.

3. **VPN-трафик никогда не проходит через Core Server.**
   Пользователи подключаются к нодам напрямую.

4. **Provisioner — единственный, кто управляет нодами.**
   Backend не знает о 3x-ui. Bot не знает о нодах.

5. **Reconciliation гарантирует eventual consistency.**
   При расхождении PostgreSQL побеждает. Provisioner исправляет ноды.

6. **Node Agent не входит в текущую architecture baseline.**
   Provisioner напрямую взаимодействует с API 3x-ui на VPN-ноде. Если
   дополнительный слой управления нодами понадобится позже, он будет вынесен
   в отдельный архитектурный этап.

---

## Architecture Decision Records

| ADR | Решение |
|---|---|
| [ADR 0001](adr/0001-core-server.md) | Архитектура Core Server |
| [ADR 0002](adr/0002-source-of-truth.md) | Backend + PostgreSQL как Source of Truth |
| [ADR 0003](adr/0003-provisioner.md) | Provisioner как отдельный сервис |
| [ADR 0004](adr/0004-node-architecture.md) | Независимость VPN-нод |
| [ADR 0005](adr/0005-project-structure.md) | Структура репозитория |

---

## Граф зависимостей

```
Telegram Bot  ──────────────► Backend API v1
Sub Hub       ──────────────► Backend Internal API
Provisioner   ──────────────► Backend Internal API
                                    │
Robokassa     ──── webhook ────► Backend
                                    │
                             PostgreSQL (shared)

Provisioner   ──────────────► 3x-ui Нода 1
Provisioner   ──────────────► 3x-ui Нода 2
Provisioner   ──────────────► 3x-ui Нода N
```

Никаких обратных зависимостей. Нет циклов.

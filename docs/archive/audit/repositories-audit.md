# Аудит репозиториев BALAGAN и StuffNET

Дата: 2026-06-17

Область аудита:

- BALAGAN: локальный репозиторий `/Users/tim2la/Documents/BalaganVPN`, remote `git@github.com:Tim2la/BalagaVPN.git`.
- StuffNET: audit clone `/tmp/stuffnet-audit`, remote `git@github.com:dez1ros/stuffnet.git`.
- Во время аудита не выполнялись deploy, production edits, изменения Xray/3x-ui, изменения users/subscriptions/ports, data migration, переписывание Git history или копирование secrets.

## Краткое резюме

- Сильнее по backend: StuffNET. В нем есть полноценная backend-архитектура: FastAPI, PostgreSQL schema, Alembic migrations, repositories, services, payment webhooks, balance ledger, referrals, nodes, devices, admin API и tests.
- Сильнее по bot/web для текущего production: BALAGAN. Он уже отражает рабочий production-flow BALAGAN: Telegram bot, 3x-ui, `balagan-sub`, текущие subscription links и customer-facing сайт/legal pages.
- Главный риск слияния: потерять или рассинхронизировать active access из-за трех источников правды: BALAGAN bot SQLite, `balagan-sub` SQLite и state в 3x-ui/Xray.
- Рекомендуемый следующий порядок: freeze production changes, сделать backups, построить read-only migration inventory, переносить backend-идеи StuffNET через BALAGAN-compatible adapters и переносить users только после dry-run reconciliation.

## Целевая структура BALAGAN-STUFF

```text
balagan-platform/
├── apps/
│   ├── bot/
│   ├── web/
│   └── admin/
├── services/
│   ├── billing/
│   ├── subscriptions/
│   ├── provisioning/
│   └── analytics/
├── docs/
│   ├── audit/
│   ├── architecture/
│   ├── merge/
│   └── legal/
├── scripts/
│   ├── backup/
│   ├── migration/
│   └── maintenance/
├── .env.example
├── .gitignore
└── README.md
```

## Репозиторий BALAGAN

### Структура

- `bot/`: Telegram bot на aiogram. Содержит handlers, keyboards, screens, dashboard, scheduler, local DB models/session и VPN service adapters.
- `bot/handlers/`: customer и admin flows: start, account, buy, payments, callbacks, admin.
- `bot/services/`: pricing, subscription application, diagnostics, Marzban adapter, 3x-ui adapter, node client, multi-node sync, BALAGAN helpers.
- `bot/db/`: SQLAlchemy async SQLite models/session для bot state.
- `balagan-sub/`: Flask subscription microservice на production port `2097`; генерирует base64 subscription profiles с корректными VLESS Reality params.
- `balagan-sub/app/main.py`: текущий source of truth для customer subscription links; хранит SQLite tables `users`, `user_nodes`, `audit_log`.
- `server/`: historical и operational infra notes/scripts. Есть Cloudflare WS/TLS examples, Xray config example, MTProto setup script, static web/legal pages.
- `server/cloudflare_ws_tls/site/`: BALAGAN website, support, privacy, oferta и assets.
- `scripts/`: operational helpers, включая read-only `validate_sub.py` и DE backfill helper.
- `tests/`: pytest coverage для 3x-ui client, subscription backend, diagnostics, multi-node behavior и scripts.
- `docs/`: architecture, infrastructure, bot, operations, rollback, roadmap, handoff/status/worklog.

### Технологический стек

- Telegram bot: Python, `aiogram`.
- Async DB: `SQLAlchemy`, `aiosqlite`.
- Scheduler: `APScheduler`.
- HTTP client: `httpx`.
- Settings: `pydantic-settings`, `python-dotenv`.
- Subscription service: Flask + SQLite.
- Deployment в текущем проекте: Docker/host networking для bot, отдельный compose для `balagan-sub`.
- VPN integrations: Marzban как reserve/historical path, active production path через 3x-ui/Xray.

### Точки входа

- Bot: `python -m bot`, entrypoint `bot/__main__.py`.
- Customer bot container: root `docker-compose.yml`, service `bot`, container `vpn_bot`, `network_mode: host`, volume `./data:/data`.
- Subscription service: `balagan-sub/app/main.py`, compose maps `2097:3000`.
- Read-only validation: `scripts/validate_sub.py`.
- DE migration helper: `scripts/backfill_de.py`, dry-run by default; `--execute` опасен без migration window.

### Зависимости

- Root `requirements.txt`: aiogram, httpx, SQLAlchemy, greenlet, aiosqlite, APScheduler, pydantic, pydantic-settings, python-dotenv.
- `balagan-sub/app/requirements.txt`: отдельные зависимости Flask subscription service.

### Переменные окружения

Root bot template содержит:

- Telegram/payment/admin: `BOT_TOKEN`, `PAYMENT_PROVIDER_TOKEN`, `ADMIN_IDS`, `DEV_MODE_NO_PAYMENT`.
- Backend selection: `VPN_BACKEND`.
- Marzban: `MARZBAN_BASE_URL`, `MARZBAN_ADMIN_USERNAME`, `MARZBAN_ADMIN_PASSWORD`, `MARZBAN_INBOUND_TAGS`, `MARZBAN_PROTOCOL`, `MARZBAN_MOCK`.
- 3x-ui primary node: `XUI_BASE_URL`, `XUI_USERNAME`, `XUI_PASSWORD`, `XUI_INBOUND_ID`, `XUI_PUBLIC_BASE_URL`.
- `balagan-sub`: `BALAGAN_SUB_BASE_URL`, `BALAGAN_SUB_PUBLIC_URL`, `BALAGAN_SUB_ADMIN_TOKEN`.
- DE auto-provisioning: `DE_XUI_BASE_URL`, `DE_XUI_USERNAME`, `DE_XUI_PASSWORD`, `DE_XUI_INBOUND_ID`, `DE_NODE_ID`, `DE_NODE_REMARK`.
- DB/runtime: `DATABASE_URL`, `LOG_LEVEL`, `TZ`.
- MTProto: `MTG_SECRET`.

`balagan-sub/.env.example` содержит:

- Xray/VLESS Reality: `SERVER_HOST`, `SERVER_PORT`, `PBK`, `SID`, `SNI`, `FLOW`, `FP`.
- Display/node: `PROFILE_TITLE`, `SERVER_REMARK`, `DEFAULT_NODE_ID`, optional `NODES_CONFIG`.
- DB: `DB_FILE`.
- Admin API: `ADMIN_TOKEN`.

### Базы данных и хранилища

- Bot SQLite: default `sqlite+aiosqlite:////data/bot.db`, volume `./data:/data`.
- Bot schema:
  - `users`: `id`, `telegram_id`, `username`, `full_name`, `marzban_username`, `sub_token`, `created_at`.
  - `payments`: `id`, `user_id`, `tariff_id`, `amount_kopecks`, `currency`, `days`, `telegram_charge_id`, `provider_charge_id`, `created_at`.
- `balagan-sub` SQLite: default `/app/data/balagan.db`.
- `balagan-sub` schema:
  - `users`: `token`, `name`, `uuid`, `remark`, `enabled`, timestamps.
  - `user_nodes`: `token`, `node_id`, `uuid`, `remark`, `enabled`, timestamps.
  - `audit_log`: audit операций admin API.
- 3x-ui panel DB, referenced by scripts: `/var/lib/docker/volumes/3xui_db/_data/x-ui.db`.

### Внешние сервисы

- Telegram Bot API.
- Telegram Payments / provider token.
- 3x-ui panel API.
- Xray/VLESS Reality.
- Public subscription endpoint `balagan-sub`.
- Marzban API как reserve/historical backend.
- Netdata monitoring через SSH tunnels по документации.
- MTProto proxy setup script.

### Платежи

- Текущий bot использует Telegram Payments через `PAYMENT_PROVIDER_TOKEN`.
- Idempotency anchor: `telegram_charge_id` в local SQLite.
- Developer/admin test path: `DEV_MODE_NO_PAYMENT` и admin grants.
- Модель платежей минимальный: tariff id, amount, days, Telegram charge id, provider charge id.

### Telegram bot integration

- aiogram handlers покрывают start/help/account/buy/payments/admin.
- Admin access через `ADMIN_IDS`.
- Customer subscription link строится по приоритету `BALAGAN_SUB_PUBLIC_URL` -> `XUI_PUBLIC_BASE_URL` -> `XUI_BASE_URL`.
- В документации явно запрещено отправлять customers 3x-ui subscription/admin QR links.

### Xray / 3x-ui integration

- Production documented as `VPN_BACKEND=xui`.
- 3x-ui manages clients on `vdska-nl`; documented NL panel `http://185.74.46.72:2053`, inbound id `1`, VLESS Reality on port `8443`.
- DE panel documented as `http://45.9.116.138:2053`, inbound id `1`, VLESS Reality on port `8443`.
- Production customer subscription source: `http://185.74.46.72:2097/sub/<token>`.
- 3x-ui subscription system на `:2096` — admin/debug only.
- `bot/services/node_client.py` работает с 3x-ui panel endpoints для inbound/client CRUD.
- `balagan-sub` строит VLESS Reality URLs на основе `host`, `port`, `pbk`, `sid`, `sni`, `fp`, `flow`, transport type.
- `scripts/validate_sub.py` read-only проверяет bot DB, 3x-ui DB, `balagan-sub` DB, `/sub` и decoded VLESS links.
- `scripts/backfill_de.py` может менять DE clients и `balagan-sub user_nodes`; использовать только в dedicated migration window.

### Секреты и чувствительные данные

- В Git-tracked files не найдены реальные `.env`, SQLite DB, `users.json`, `.pem`, `.key` или очевидные DB dumps.
- Secret-bearing variables есть в templates/code references: bot token, payment token, Marzban password, 3x-ui passwords, `balagan-sub` admin token, Reality `PBK`/`SID`, MTProto secret.
- Критический риск: реальные `.env`, DB files или panel dumps вне Git нельзя копировать в новый repo.
- Production IPs/ports задокументированы в Git. Это не secrets, но sensitive operational metadata.

### Риски BALAGAN

- High: active users зависят от согласованности bot SQLite `sub_token`, 3x-ui `subId`/UUID и `balagan-sub users/user_nodes`.
- High: изменение customer subscription behavior на `:2097` может сразу сломать client refresh.
- High: использование 3x-ui `:2096` links для customers может потерять Reality params и сломать access.
- High: `backfill_de.py --execute` может менять production state.
- Medium: Marzban и 3x-ui code paths сосуществуют; backend selection и stale docs могут вызвать operator error.
- Medium: bot DB хранит упрощенную payment model, поэтому migration в richer billing требует careful idempotency mapping.
- Medium: static legal/site content лежит в infra-oriented path и должен быть вынесен в `apps/web` / `docs/legal`.

## Репозиторий StuffNET

### Структура

- `app/`: FastAPI application и service backend.
- `app/api/`: HTTP routes, dependencies, admin auth.
- `app/config/`: typed settings и node config parsing.
- `app/db/`: SQLAlchemy base/session/types.
- `app/models/`: durable domain models.
- `app/repositories/`: storage adapters.
- `app/services/`: billing, balance, plans, subscriptions, nodes, device access, panel provisioning, Telegram notifications, background jobs, YooKassa/Crypto Bot adapters, WireGuard support.
- `app/miniapp/`: minimal Telegram Mini App placeholder.
- `bot/`: aiogram bot handlers, keyboards, middleware service injection.
- `config/tariffs.json`: runtime tariff catalog.
- `migrations/`: Alembic migrations.
- `scripts/`: migrations runner, plan seeding, WireGuard management helper.
- `tests/`: coverage для balance, payments, subscriptions, webhook idempotency, VPN service, WireGuard SSH, bot UI/keyboards, security/resilience.

### Технологический стек

- Backend: Python, FastAPI, Uvicorn.
- Telegram bot: aiogram.
- DB: PostgreSQL via async SQLAlchemy + Alembic.
- Scheduler: APScheduler.
- Payments: YooKassa API и Crypto Bot adapter.
- VPN provisioning: 3x-ui/X-UI API, VLESS, WireGuard через 3x-ui или standalone SSH script.
- SSH: paramiko.
- Crypto/QR: cryptography, qrcode.
- Reverse proxy: Caddy.
- Tests: pytest, pytest-asyncio.

### Точки входа

- HTTP app: `app/main.py`.
- Telegram webhook: `POST {WEBHOOK_PATH}`, default `/telegram/webhook`.
- Health endpoint: `GET /health`.
- Mini App: `GET /mini-app`.
- Payment webhooks: `POST /webhooks/yookassa`, `POST /webhooks/cryptobot`.
- Admin API: `/admin/*`, protected by `X-Admin-Token`.
- Compose command: migrations + `uvicorn`.

### Переменные окружения

`.env.example` содержит:

- Telegram/app: `BOT_TOKEN`, `APP_BASE_URL`, `WEBHOOK_PATH`, `TELEGRAM_BOT_URL`.
- DB: `POSTGRES_PASSWORD`, `DB_URL`, `DB_URL_SYNC`.
- Admin: `ADMIN_TELEGRAM_IDS`, `ADMIN_API_TOKEN`.
- YooKassa: `YOOKASSA_SHOP_ID`, `YOOKASSA_SECRET_KEY`, `YOOKASSA_RETURN_URL`, `YOOKASSA_WEBHOOK_SECRET`, `YOOKASSA_PENDING_TIMEOUT_MINUTES`.
- Crypto Bot: `CRYPTO_BOT_TOKEN`.
- Tariffs/referrals: `TARIFF_CATALOG_PATH`, `REFERRAL_BONUS_PERCENT`.
- VPN/nodes: `VPN_NODES_JSON`, `XUI_REQUEST_TIMEOUT_SECONDS`.
- WireGuard: `WIREGUARD_DNS`, `WIREGUARD_MTU`.
- Background jobs: `DISABLE_EXPIRED_CRON`, `RECONCILE_PENDING_CRON`, `CANCEL_STALE_PAYMENTS_CRON`, `WIREGUARD_AUDIT_CRON`.

`VPN_NODES_JSON` может содержать panel credentials, base URLs, inbound IDs, subscription base URLs, WireGuard SSH host/port/user/password/key/script/interface. Это мощный, но sensitive механизм.

### Базы данных и хранилища

- PostgreSQL database `stuffbot`.
- Alembic migrations создают и развивают:
  - `users`;
  - `plans`;
  - `subscriptions`;
  - `payments`;
  - `webhook_events`;
  - `balance_transactions`;
  - `vpn_nodes`;
  - `vpn_clients`;
  - `subscription_devices`;
  - `panel_accounts`;
  - `device_migrations`;
  - `referral_rewards`.
- Domain models включают admin flags, wallet balance, referral code, device limits, node metadata, panel account payloads, webhook idempotency и payment/provider payloads.

### Платежи

- Balance-first model: user top-up, затем purchase/extend subscription.
- `PaymentService` поддерживает YooKassa и Crypto Bot.
- Idempotency:
  - provider `idempotence_key`;
  - `webhook_events` с source/event/hash/external id;
  - pending payment reuse;
  - reconciliation jobs.
- YooKassa может работать в mock mode без credentials.
- Crypto Bot path требует отдельной production verification.

### Telegram bot integration

- aiogram bot с profile, top-up, tariffs, subscriptions, devices, referrals, admin flows.
- Webhook delivery через FastAPI.
- Middleware injects service layer into handlers.
- Bot UI богаче BALAGAN: wallet, multiple subscriptions/devices, referrals, admin balance/grant/revoke/search.
- Mini App placeholder не является полноценной production web app.

### Xray / 3x-ui / WireGuard integration

- Node configuration через `VPN_NODES_JSON` и persisted `vpn_nodes`.
- `PanelGateway` provisions VLESS clients через 3x-ui endpoints и строит subscription URLs или direct VLESS URLs.
- Default 3x-ui subscription base fallback: `https://{node.host}:2096`.
- Поддерживает VLESS и WireGuard tariffs.
- WireGuard может управляться через 3x-ui inbound или standalone SSH script.
- Node model хранит `panel_username` и `panel_password` в DB; перед production это нужно redesign.
- Provisioning model сильнее, но не aligned с BALAGAN `balagan-sub :2097` customer subscription source.

### Секреты и чувствительные данные

- В Git-tracked files не найдены реальные `.env`, DB dumps, `.pem`, `.key`, SQLite/Postgres dumps.
- Secret-bearing settings: bot token, admin API token, YooKassa secret, Crypto Bot token, Postgres password, panel passwords, WireGuard SSH password/key path, node JSON.
- Критический архитектурный риск: `VPN_NODES_JSON` может содержать panel credentials и seed `vpn_nodes.panel_password`; нужен secrets strategy.

### Риски StuffNET

- High: default subscription URL `:2096` конфликтует с BALAGAN rule, что customers используют `balagan-sub :2097`.
- High: прямой provisioning и богатая data model могут duplicate/orphan/revoke active panel clients при blind switch.
- High: panel credentials в `VPN_NODES_JSON`/DB требуют secret management.
- Medium: Crypto Bot implementation требует live-provider verification.
- Medium: migrations нужно проверить на empty DB и сравнить с models.
- Medium: Docker/Caddy/ports отличаются от текущего BALAGAN production shape.
- Low/Medium: Mini App placeholder не заменяет BALAGAN web/legal content.

## Дублирующиеся компоненты

- Telegram bot flows.
- Users/payments/tariffs/subscriptions/access/admin grants.
- 3x-ui integration.
- Node/provisioning logic.
- Docker/runtime config в исходных проектах.
- Pytest coverage.

## Что оставить из BALAGAN

- Production subscription contract: `balagan-sub :2097`.
- Existing 3x-ui assumptions: `subId`, UUID sync, inbound id, flow, `limit_ip`, NL/DE behavior.
- Read-only validator `scripts/validate_sub.py`.
- Operational docs и rollback/handoff knowledge.
- Текущие BALAGAN site/legal/support assets.
- Customer copy/UX, отражающие текущие инструкции.
- Правило: 3x-ui `:2096` не отправлять customers.

## Что взять из StuffNET

- Backend layering: services/repositories.
- Billing, balance ledger, webhook idempotency, reconciliation.
- Rich subscription/device/node/panel-account model.
- Концепции admin API.
- Реферальная модель.
- Test approach.

## Что опасно переносить без проверки

- Любой код, который пишет в 3x-ui/Xray/Marzban.
- StuffNET `PanelGateway` до адаптации к `balagan-sub :2097`.
- Генерацию customer links через 3x-ui `:2096`.
- `backfill_de.py --execute`.
- Production IPs, ports, inbound IDs, UUID/subId relationships.
- Plaintext panel credentials в DB.
- Payment provider activation и webhook handling.
- Миграции, которые пытаются вывести expiry только из неполной payment history.


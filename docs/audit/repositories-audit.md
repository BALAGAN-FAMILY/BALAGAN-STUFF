# Audit: BALAGAN and StuffNET Repositories

Date: 2026-06-17

Scope:

- BALAGAN local repository: `/Users/tim2la/Documents/BalaganVPN`, remote `git@github.com:Tim2la/BalagaVPN.git`.
- StuffNET audit clone: `/tmp/stuffnet-audit`, remote `git@github.com:dez1ros/stuffnet.git`.
- No deployment, production edits, Xray/3x-ui edits, user edits, subscription edits, port edits, data migration, Git history rewrite, or secret copying was performed.

## Executive Summary

- Stronger backend: StuffNET. It has a full FastAPI service, PostgreSQL schema, Alembic migrations, repositories, services, payment webhooks, balance ledger, referrals, nodes, devices, admin API, and tests.
- Stronger bot/web for current BALAGAN production: BALAGAN. It is already aligned with the working BALAGAN 3x-ui + balagan-sub production flow and contains the current website/legal/static assets under `server/cloudflare_ws_tls/site`.
- Main merge risk: losing or desynchronizing active access by confusing three different sources of truth: BALAGAN bot SQLite, balagan-sub SQLite, and 3x-ui/Xray panel state. Payment/subscription identity mapping is the critical risk.
- Recommended next actions: freeze production changes, take backups, build read-only migration inventory, create a staging monorepo, port StuffNET backend modules behind BALAGAN-compatible adapters, then migrate users only after dry-run reconciliation passes.

## Target Monorepo Structure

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
├── packages/
│   ├── shared/
│   └── config/
├── infra/
│   ├── docker/
│   ├── nginx/
│   ├── deploy/
│   └── monitoring/
├── docs/
│   ├── audit/
│   ├── architecture/
│   ├── api/
│   └── legal/
├── scripts/
│   ├── backup/
│   ├── migration/
│   └── maintenance/
├── .env.example
├── docker-compose.yml
├── README.md
└── CHANGELOG.md
```

## BALAGAN Repository

### Structure

- `bot/`: aiogram Telegram bot. Contains handlers, keyboards, screens, dashboard rendering, scheduler, local DB models/session, and VPN service adapters.
- `bot/handlers/`: customer and admin flows: start, account, buy, payments, callbacks, admin.
- `bot/services/`: pricing, subscription application, diagnostics, Marzban adapter, 3x-ui adapter, node client, multi-node sync, balagan helpers.
- `bot/db/`: SQLAlchemy async SQLite models/session for bot state.
- `balagan-sub/`: Flask subscription microservice on production port `2097`; emits base64 subscription profiles with correct VLESS Reality params.
- `balagan-sub/app/main.py`: subscription source of truth for customer subscription links, with SQLite tables `users`, `user_nodes`, `audit_log`.
- `server/`: historical and operational infra notes/scripts. Includes Cloudflare WS/TLS examples, Xray config example, MTProto setup script, static web/legal pages.
- `server/cloudflare_ws_tls/site/`: BALAGAN website, support, privacy, oferta, and assets.
- `scripts/`: read-only validation and DE backfill helper. `backfill_de.py` is dry-run by default but dangerous with `--execute`.
- `tests/`: pytest coverage for 3x-ui client, subscription backend, diagnostics, multi-node behavior, scripts.
- `docs/`: operational documentation, architecture, handoff, rollback, status, roadmap.
- Root `Dockerfile`, `docker-compose.yml`, `.env.example`, `requirements.txt`, `README.md`.

### Technology Stack

- Python Telegram bot: `aiogram 3.28.2`.
- Async DB: `SQLAlchemy 2.0`, `aiosqlite`.
- Scheduling: `APScheduler`.
- HTTP clients: `httpx`.
- Settings: `pydantic-settings`, `python-dotenv`.
- Subscription service: Flask + SQLite.
- Deployment: Docker, host networking for bot, separate `balagan-sub` compose.
- VPN integrations: Marzban reserve path, active 3x-ui/Xray production path.

### Entry Points

- Bot: `python -m bot`, implemented by `bot/__main__.py`.
- Customer bot compose: root `docker-compose.yml`, service `bot`, container `vpn_bot`, `network_mode: host`, volume `./data:/data`.
- Subscription service: `balagan-sub/app/main.py`, compose maps `2097:3000`.
- Validation helper: `scripts/validate_sub.py`.
- DE migration helper: `scripts/backfill_de.py`, dry-run unless `--execute`.

### Dependencies

- Root `requirements.txt`: aiogram, httpx, SQLAlchemy, greenlet, aiosqlite, APScheduler, pydantic, pydantic-settings, python-dotenv.
- `balagan-sub/app/requirements.txt`: separate Flask subscription service dependencies.

### Environment Variables

Root bot env template includes:

- Telegram/payment/admin: `BOT_TOKEN`, `PAYMENT_PROVIDER_TOKEN`, `ADMIN_IDS`, `DEV_MODE_NO_PAYMENT`.
- Backend selection: `VPN_BACKEND`.
- Marzban: `MARZBAN_BASE_URL`, `MARZBAN_ADMIN_USERNAME`, `MARZBAN_ADMIN_PASSWORD`, `MARZBAN_INBOUND_TAGS`, `MARZBAN_PROTOCOL`, `MARZBAN_MOCK`.
- 3x-ui primary node: `XUI_BASE_URL`, `XUI_USERNAME`, `XUI_PASSWORD`, `XUI_INBOUND_ID`, `XUI_PUBLIC_BASE_URL`.
- balagan-sub: code expects `BALAGAN_SUB_BASE_URL`, `BALAGAN_SUB_PUBLIC_URL`, `BALAGAN_SUB_ADMIN_TOKEN`.
- DE auto-provisioning: `DE_XUI_BASE_URL`, `DE_XUI_USERNAME`, `DE_XUI_PASSWORD`, `DE_XUI_INBOUND_ID`, `DE_NODE_ID`, `DE_NODE_REMARK`.
- DB/runtime: `DATABASE_URL`, `LOG_LEVEL`, `TZ`.
- MTProto: `MTG_SECRET`.

`balagan-sub/.env.example` includes:

- Xray/VLESS Reality: `SERVER_HOST`, `SERVER_PORT`, `PBK`, `SID`, `SNI`, `FLOW`, `FP`.
- Display/node: `PROFILE_TITLE`, `SERVER_REMARK`, `DEFAULT_NODE_ID`, optional `NODES_CONFIG`.
- DB: `DB_FILE`.
- Admin API: `ADMIN_TOKEN`.

### Databases and Data Stores

- Bot SQLite: default `sqlite+aiosqlite:////data/bot.db`, mounted from `./data:/data` in the bot container.
- Bot schema:
  - `users`: `id`, `telegram_id`, `username`, `full_name`, `marzban_username`, `sub_token`, `created_at`.
  - `payments`: `id`, `user_id`, `tariff_id`, `amount_kopecks`, `currency`, `days`, `telegram_charge_id`, `provider_charge_id`, `created_at`.
- balagan-sub SQLite: default `/app/data/balagan.db`.
- balagan-sub schema:
  - `users`: `token`, `name`, `uuid`, `remark`, `enabled`, timestamps.
  - `user_nodes`: `token`, `node_id`, `uuid`, `remark`, `enabled`, timestamps.
  - `audit_log`: operation audit for admin changes.
- 3x-ui panel DB referenced by scripts: `/var/lib/docker/volumes/3xui_db/_data/x-ui.db`.

### External Services

- Telegram Bot API.
- Telegram Payments with provider token from BotFather / YooKassa-style provider token.
- 3x-ui panel API.
- Xray/VLESS Reality.
- balagan-sub public subscription endpoint.
- Marzban API as reserve/historical backend.
- Netdata monitoring is documented as SSH-tunnel-only.
- MTProto proxy setup script exists.

### Payments

- Current bot uses Telegram Payments through `PAYMENT_PROVIDER_TOKEN`.
- Payment idempotency anchor: `telegram_charge_id` in local SQLite.
- Developer/admin test path: `DEV_MODE_NO_PAYMENT` and grant flows.
- Payment records are minimal compared to StuffNET: tariff id, amount, days, Telegram charge id, provider charge id.

### Telegram Bot Integration

- aiogram handlers cover start/help/account/buy/payments/admin.
- Admin access uses `ADMIN_IDS`.
- Customer subscription link is generated from `BALAGAN_SUB_PUBLIC_URL` first, then `XUI_PUBLIC_BASE_URL`, then `XUI_BASE_URL`.
- Docs explicitly warn not to send 3x-ui subscription/admin QR links to customers.

### Xray / 3x-ui Integration

- Production documented as `VPN_BACKEND=xui`.
- 3x-ui manages clients on `vdska-nl`; documented NL panel `http://185.74.46.72:2053`, inbound id `1`, VLESS Reality on port `8443`.
- DE panel documented as `http://45.9.116.138:2053`, inbound id `1`, VLESS Reality on port `8443`.
- Production customer subscription source: `http://185.74.46.72:2097/sub/<token>`.
- 3x-ui subscription system on `:2096` is admin/debug only and must not become customer source without redesign.
- `bot/services/node_client.py` talks to 3x-ui panel endpoints for inbound/client CRUD.
- `balagan-sub` builds VLESS Reality URLs using `host`, `port`, `pbk`, `sid`, `sni`, `fp`, `flow`, transport type.
- `scripts/validate_sub.py` reads bot DB, 3x-ui DB, balagan-sub DB, `/sub`, and decoded VLESS links without writes.
- `scripts/backfill_de.py` can sync DE clients and balagan-sub node entries; must not be executed outside a controlled migration window.

### Secrets and Sensitive Data

- No Git-tracked `.env`, SQLite DB, `users.json`, `.pem`, `.key`, or obvious DB dumps were found by file-name scan.
- Secret-bearing variables are present in templates and code references: bot token, payment token, Marzban password, 3x-ui passwords, balagan-sub admin token, Reality `PBK`/`SID`, MTProto secret.
- Critical risk if real `.env`, DB files, or panel dumps exist outside Git under production paths. They must not be copied into the new repository.
- Production IPs and ports are documented in Git. These are infrastructure identifiers, not secret values, but should be treated as sensitive operational metadata.

### Risks

- High: active users depend on consistency among bot SQLite `sub_token`, 3x-ui client `subId`/UUID, and balagan-sub `users/user_nodes`.
- High: changing `:2097` customer subscription behavior can immediately break client refreshes.
- High: using 3x-ui `:2096` links for customers may omit required Reality params and break access.
- High: `backfill_de.py --execute` can alter production DE/3x-ui/balagan-sub state.
- Medium: Marzban and 3x-ui code paths coexist; backend selection and stale docs can cause operator error.
- Medium: bot DB has limited payment model, so migration to richer billing requires careful idempotency mapping.
- Medium: static legal/site content exists under infra-oriented path and should be separated into `apps/web` and `docs/legal`.

## StuffNET Repository

### Structure

- `app/`: FastAPI application and service backend.
- `app/api/`: HTTP routes, dependencies, admin auth.
- `app/config/`: typed settings and node config parsing.
- `app/db/`: SQLAlchemy base/session/types.
- `app/models/`: durable domain models.
- `app/repositories/`: storage adapters.
- `app/services/`: billing, balance, plans, subscriptions, nodes, device access, panel provisioning, Telegram notifications, background jobs, YooKassa/Crypto Bot adapters, WireGuard support.
- `app/miniapp/`: minimal Telegram Mini App placeholder.
- `bot/`: aiogram bot handlers, keyboards, middleware service injection.
- `config/tariffs.json`: runtime tariff catalog.
- `migrations/`: Alembic migrations.
- `scripts/`: migrations runner, plan seeding, WireGuard management helper.
- `tests/`: coverage for balance, payments, subscriptions, webhook idempotency, VPN service, WireGuard SSH, bot UI/keyboards, security/resilience.
- Root `Dockerfile`, `docker-compose.yml`, `Caddyfile`, `.env.example`, `requirements.txt`, `README.md`.

### Technology Stack

- Python backend: FastAPI + Uvicorn.
- Telegram bot: aiogram `3.20.0.post0`.
- DB: PostgreSQL 16 via async SQLAlchemy + Alembic migrations.
- Sync migration DB driver: psycopg.
- Async DB driver: asyncpg.
- Scheduling: APScheduler.
- Payments: YooKassa direct API and Crypto Bot adapter.
- VPN provisioning: 3x-ui/X-UI API, VLESS, WireGuard through 3x-ui or standalone SSH script.
- SSH: paramiko.
- Crypto/QR: cryptography, qrcode.
- Reverse proxy: Caddy.
- Tests: pytest, pytest-asyncio.

### Entry Points

- HTTP app: `app/main.py`, FastAPI app `app`.
- Telegram webhook: `POST {WEBHOOK_PATH}`, default `/telegram/webhook`.
- Health: `GET /health`.
- Mini app: `GET /mini-app`.
- Payment webhooks: `POST /webhooks/yookassa`, `POST /webhooks/cryptobot`.
- Admin API: `/admin/*`, protected by `X-Admin-Token`.
- Compose app command: `python scripts/run_migrations.py && uvicorn app.main:app --host 0.0.0.0 --port 8000`.

### Dependencies

- `requirements.txt`: aiogram, alembic, APScheduler, asyncpg, aiosqlite, fastapi, greenlet, httpx, pydantic-settings, python-dotenv, SQLAlchemy, uvicorn, psycopg, cryptography, paramiko, qrcode, pytest, pytest-asyncio.

### Environment Variables

`.env.example` includes:

- Telegram/app: `BOT_TOKEN`, `APP_BASE_URL`, `WEBHOOK_PATH`, `TELEGRAM_BOT_URL`.
- DB: `POSTGRES_PASSWORD`, `DB_URL`, `DB_URL_SYNC`.
- Admin: `ADMIN_TELEGRAM_IDS`, `ADMIN_API_TOKEN`.
- YooKassa: `YOOKASSA_SHOP_ID`, `YOOKASSA_SECRET_KEY`, `YOOKASSA_RETURN_URL`, `YOOKASSA_WEBHOOK_SECRET`, `YOOKASSA_PENDING_TIMEOUT_MINUTES`.
- Crypto Bot: `CRYPTO_BOT_TOKEN`.
- Tariffs/referrals: `TARIFF_CATALOG_PATH`, `REFERRAL_BONUS_PERCENT`.
- VPN/nodes: `VPN_NODES_JSON`, `XUI_REQUEST_TIMEOUT_SECONDS`.
- WireGuard: `WIREGUARD_DNS`, `WIREGUARD_MTU`.
- Background jobs: `DISABLE_EXPIRED_CRON`, `RECONCILE_PENDING_CRON`, `CANCEL_STALE_PAYMENTS_CRON`, `WIREGUARD_AUDIT_CRON`.

`VPN_NODES_JSON` can include panel credentials, base URLs, inbound IDs, subscription base URLs, WireGuard SSH host/port/user/password/key/script/interface. This makes it powerful but sensitive.

### Databases and Data Stores

- PostgreSQL database `stuffbot` in compose volume `postgres_data_v3`.
- Alembic migrations create and evolve:
  - `users`
  - `plans`
  - `subscriptions`
  - `payments`
  - `webhook_events`
  - `balance_transactions`
  - `vpn_nodes`
  - `vpn_clients`
  - `subscription_devices`
  - `panel_accounts`
  - `device_migrations`
  - `referral_rewards`
- Domain models also include admin flags, wallet balance, referral code, device limits, node metadata, panel account payloads, webhook idempotency, and payment/provider payloads.

### External Services

- Telegram Bot API and webhook runtime.
- YooKassa API `https://api.yookassa.ru/v3/payments`.
- Crypto Bot API adapter.
- 3x-ui/X-UI panel API.
- Standalone WireGuard nodes through SSH and `/usr/local/bin/stuffnet-wg-manage`.
- Caddy public reverse proxy.
- PostgreSQL.

### Payments

- Balance-first model: users top up wallet, then buy/extend subscriptions.
- `PaymentService` supports YooKassa and Crypto Bot.
- Idempotency:
  - provider `idempotence_key`
  - `webhook_events` with source/event/hash/external id
  - pending payment reuse
  - reconciliation jobs
- YooKassa can operate in mock mode when credentials are absent, returning local mock confirmation URLs.
- Crypto Bot service currently creates synthetic invoice IDs in the inspected code path; it must be verified before production use.

### Telegram Bot Integration

- aiogram bot with profile, top-up, tariffs, subscriptions, devices, referrals, admin flows.
- Webhook delivery is handled by FastAPI `app/main.py`.
- Middleware injects service layer into handlers.
- Bot UI includes richer flows than BALAGAN: wallet, multiple subscriptions/devices, referrals, admin balance/grant/revoke/search flows.
- Mini App placeholder exists but is not a complete production web app.

### Xray / 3x-ui / WireGuard Integration

- Node configuration is stored via `VPN_NODES_JSON` and persisted to `vpn_nodes`.
- `PanelGateway` provisions VLESS clients through 3x-ui endpoints and builds either 3x-ui subscription URLs or direct VLESS URLs.
- Default 3x-ui subscription base fallback is `https://{node.host}:2096`.
- Supports VLESS and WireGuard tariffs.
- WireGuard can be managed via 3x-ui inbound or standalone SSH script.
- Node model stores `panel_username` and `panel_password` in DB; this is operationally risky and should be redesigned before production.
- The StuffNET provisioning model is richer than BALAGAN but not yet aligned with BALAGAN's `balagan-sub :2097` customer subscription source.

### Secrets and Sensitive Data

- No Git-tracked `.env`, DB dumps, `.pem`, `.key`, or SQLite/Postgres dump files were found by file-name scan.
- Secret-bearing settings are extensive: bot token, admin API token, YooKassa secret, Crypto Bot token, Postgres password, panel passwords, WireGuard SSH password/key path, node JSON.
- Critical design risk: `VPN_NODES_JSON` includes panel credentials and can seed `vpn_nodes.panel_password`; production must not store this plaintext without an explicit secrets strategy.

### Risks

- High: StuffNET's subscription URL default `:2096` conflicts with BALAGAN's production rule that customers must use `balagan-sub :2097`.
- High: StuffNET has direct provisioning and richer data model; blindly switching source of truth can revoke, duplicate, or orphan active panel clients.
- High: panel credentials in `VPN_NODES_JSON`/DB need secret management before production.
- Medium: Crypto Bot implementation needs live-provider verification.
- Medium: migrations evolved quickly; final schema should be validated by applying all Alembic migrations to empty DB and comparing to models.
- Medium: Caddy/Docker ports differ from BALAGAN current host-network production shape.
- Low/Medium: mini app is placeholder, not a replacement for BALAGAN web/legal content.

## Duplicated Components

- Telegram bot flows: both repositories have aiogram bots with profile, tariffs, subscription access, admin functionality.
- Subscription/payment concepts: both have users, payments, tariffs, subscriptions/access, admin grants.
- 3x-ui integration: BALAGAN has a production-focused 3x-ui client; StuffNET has broader `PanelGateway`.
- Node/provisioning logic: BALAGAN supports primary NL and optional DE through balagan-sub; StuffNET has generic node/device model.
- Docker/runtime config: both have Dockerfile, docker-compose, `.env.example`.
- Tests: both have pytest suites around bot/VPN/payment behavior.

## Components to Keep from BALAGAN

- Current production subscription contract: `balagan-sub` on `:2097` as customer source.
- Existing 3x-ui production assumptions: `subId`, UUID sync, inbound id, flow, `limit_ip`, NL/DE node behavior.
- Read-only validation script `scripts/validate_sub.py`.
- Current rollback/operations/handoff knowledge in `docs/`.
- Current BALAGAN site/legal/support static assets.
- Bot copy/UX where it reflects active BALAGAN customer instructions and support.
- Production caution rules around 3x-ui `:2096`.

## Components to Take from StuffNET

- FastAPI backend structure and service/repository layering.
- PostgreSQL + Alembic schema foundation.
- Billing, wallet ledger, webhook idempotency, payment reconciliation patterns.
- Rich subscription/device/node/panel-account model.
- Admin HTTP API pattern with token protection.
- Referral and balance transaction model if it matches business requirements.
- Test strategy around payments, subscriptions, security, and background jobs.

## Dangerous to Transfer Without Verification

- Any code that writes to 3x-ui/Xray/Marzban.
- StuffNET `PanelGateway` provisioning until it is adapted to BALAGAN's `balagan-sub :2097` contract.
- StuffNET default subscription link generation to `:2096`.
- BALAGAN `backfill_de.py --execute`.
- BALAGAN production IPs, ports, inbound IDs, UUID/subId relationships.
- StuffNET panel credential storage in DB.
- Payment provider activation and webhook handling.
- Any migration that infers subscription expiry from incomplete payment history.


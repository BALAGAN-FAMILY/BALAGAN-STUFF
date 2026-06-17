# План миграции данных

Дата: 2026-06-17

Документ является планом. Он не переносит users, subscriptions, payments, Xray, 3x-ui, ports или production configs.

## Источники данных

### BALAGAN bot SQLite

Runtime location:

- container path: `/data/bot.db`;
- host-mounted from compose: `./data:/data`;
- config key: `DATABASE_URL`.

Tables:

- `users`
  - `id`: internal integer id.
  - `telegram_id`: основной внешний user identity.
  - `username`: Telegram username.
  - `full_name`: Telegram display name.
  - `marzban_username`: historical/provisioning identifier, обычно `tg_<telegram_id>`.
  - `sub_token`: 3x-ui/`balagan-sub` subscription token.
  - `created_at`: timestamp.
- `payments`
  - `id`: internal payment id.
  - `user_id`: FK to `users`.
  - `tariff_id`: BALAGAN tariff id (`m1`, `m3`, `m12`).
  - `amount_kopecks`: amount.
  - `currency`: default `RUB`.
  - `days`: subscription extension days.
  - `telegram_charge_id`: Telegram payment idempotency key.
  - `provider_charge_id`: provider charge id.
  - `created_at`: timestamp.

### BALAGAN `balagan-sub` SQLite

Runtime location:

- container path: `/app/data/balagan.db`;
- config key: `DB_FILE`.

Tables:

- `users`
  - `token`: subscription URL token, primary key.
  - `name`: display/internal label.
  - `uuid`: VLESS UUID для legacy/default node.
  - `remark`: subscription link remark.
  - `enabled`: access flag.
  - `created_at`, `updated_at`: epoch ms.
- `user_nodes`
  - `token`: FK to `users.token`.
  - `node_id`: node code, например `nl` или `de`.
  - `uuid`: per-node client UUID.
  - `remark`: node/user link remark.
  - `enabled`: per-node access flag.
  - `created_at`, `updated_at`: epoch ms.
- `audit_log`
  - `id`: row id.
  - `ts`: epoch ms.
  - `op`: operation.
  - `token`: affected token.
  - `changes`: JSON payload.
  - `client_ip`: requester IP.

### 3x-ui panel DB

Referenced path:

- `/var/lib/docker/volumes/3xui_db/_data/x-ui.db`

Read-only fields, которые используют текущие validators:

- client email / Telegram id label;
- client UUID;
- `sub_id`;
- `limit_ip`;
- `expiry_time`;
- `enable`;
- inbound id;
- flow/security metadata.

Эту DB нельзя читать напрямую из production без backup/read-only mount и отдельного approval.

### StuffNET PostgreSQL model

Целевая схема из Alembic/models:

- `users`: Telegram identity, admin flag, wallet balance, referral state.
- `plans`: tariff plan definitions.
- `subscriptions`: status, protocol, tariff snapshots, price/duration snapshots, device limits, expiry/reminder timestamps, default node code.
- `payments`: payment type, provider, status, amount/currency, provider payment id, idempotence key, confirmation URL, raw payload, paid timestamp.
- `webhook_events`: provider webhook idempotency/audit.
- `balance_transactions`: wallet ledger.
- `vpn_nodes`: node metadata.
- `vpn_clients`: user/subscription/node client records.
- `subscription_devices`: per-subscription devices.
- `panel_accounts`: panel payloads/config payloads.
- `device_migrations`: migration audit.
- `referral_rewards`: referral rewards.

## Инвентаризация пользовательских данных

Данные, которые есть или могут быть inferred:

- Telegram id;
- Telegram username;
- first/full name;
- admin status;
- referral code/referrer;
- wallet balance;
- payments and provider identifiers;
- active subscription token;
- subscription expiry;
- VLESS UUID / WireGuard peer identifiers;
- device names/count;
- panel account metadata and access URLs;
- audit logs and webhook payloads.

Raw access URLs, full subscription URLs, provider payloads и panel credentials нельзя коммитить.

## Сопоставление пользователей

Canonical user key:

- `telegram_id`.

Secondary keys:

- BALAGAN `users.id` действует только внутри old bot DB.
- BALAGAN `users.sub_token` maps to `balagan-sub users.token` and 3x-ui `subId`.
- `marzban_username` или 3x-ui email label обычно maps to `tg_<telegram_id>`.
- Целевой `users.id` будет новым internal id.

Обязательная таблица сопоставления для dry-run:

```text
telegram_id
old_bot_user_id
old_marzban_username
sub_token
balagan_sub_token_exists
balagan_sub_uuid
balagan_sub_nodes
xui_client_uuid
xui_sub_id
xui_enabled
xui_expiry_time
new_user_id
new_subscription_id
new_device_id
new_panel_account_id
migration_status
notes
```

## Сопоставление подписок

BALAGAN subscription state распределен между:

- bot DB `users.sub_token`;
- bot DB payment history;
- 3x-ui expiry/enabled state;
- `balagan-sub` token/UUID/node rows.

Целевую строку подписки нужно создавать по panel/subscription reality, а не только по payment history:

- `user_id`: mapped target user.
- `status`: active, expired или disabled по panel/balagan-sub state.
- `protocol`: current production `vless`.
- `tariff_code`: latest reliable payment или `legacy-import`.
- `tariff_title_snapshot`: inferred/legacy title.
- `price_snapshot_rub`: latest reliable payment или review placeholder.
- `duration_days_snapshot`: latest reliable payment.
- `device_limit`: verify actual panel `limit_ip`; current BALAGAN default is 2.
- `default_node_code`: `nl`, если нет verified `de`.
- `started_at`: first payment или old `created_at`.
- `expiry_at`: source of truth from 3x-ui `expiry_time`.

Нельзя shortening active subscriptions, если payment history неполная. На initial import panel expiry wins.

## Сопоставление платежей

BALAGAN payment rows импортируются как historical payments:

- `user_id`: mapped target user id.
- `payment_type`: `subscription_purchase` или legacy equivalent.
- `provider`: `telegram_payments`.
- `status`: `succeeded`, если row создан successful payment handler.
- `amount`: `amount_kopecks / 100`.
- `currency`: old `currency`.
- `provider_payment_id`: old `provider_charge_id`, если есть.
- `idempotence_key`: stable derived key, например `telegram:<telegram_charge_id>`.
- `raw_payload_json`: minimal JSON без secrets.
- `paid_at`: old `created_at`.
- `plan_id`: только при confident tariff match.

Telegram charge IDs должны оставаться unique. Нельзя replay provider calls.

## Сопоставление нод и доступа

Для каждого active `sub_token`:

1. Read bot user row.
2. Read `balagan-sub users` row by token.
3. Read `balagan-sub user_nodes` rows by token.
4. Read 3x-ui client by `subId` or UUID/email label from backup.
5. Verify:
   - token equality;
   - UUID equality for NL/default node;
   - enabled flag;
   - expiry;
   - inbound id;
   - generated subscription contains expected VLESS links.
6. Create target metadata:
   - `subscription`;
   - `subscription_device`;
   - `panel_account` или `vpn_client` with old UUID/subId metadata.

Во время import нельзя вызывать panel write APIs. Первый migration pass должен быть metadata import only.

## Этапы миграции

### Этап 0: Бэкап и заморозка изменений

- Freeze production writes, если бизнес может позволить.
- Зафиксировать окно заморозки изменений.
- Сделать бэкап bot DB, `balagan-sub` DB, 3x-ui DB, Xray config, 3x-ui config, `.env`, compose files.
- Зафиксировать версии контейнеров и image IDs.

### Этап 1: Read-only inventory

- Counts:
  - bot users;
  - bot users with `sub_token`;
  - bot payments;
  - `balagan-sub` users;
  - `balagan-sub user_nodes` by node;
  - 3x-ui clients by inbound;
  - active/expired/disabled clients.
- Mismatch report:
  - bot token missing in `balagan-sub`;
  - `balagan-sub` token missing in bot;
  - token missing in 3x-ui;
  - UUID mismatch;
  - expiry mismatch;
  - enabled mismatch;
  - duplicate Telegram ids/tokens.

### Этап 2: Staging import

- Восстановить backups в staging.
- Запускать import scripts только в staging.
- Не использовать real provider tokens.
- Не вызывать production Telegram, YooKassa, Crypto Bot, 3x-ui или Xray write endpoints.
- Сгенерировать target data.
- Сравнить counts и per-user access output.

### Этап 3: Dual-read validation

- Для sample users:
  - old `/sub/<token>` output;
  - new subscription service output;
  - decoded VLESS links;
  - profile title;
  - node list.
- Проверить, что new system может отвечать на bot "my VPN" views без изменения panel state.

### Этап 4: Controlled pilot

- Test users only.
- Old `balagan-sub` remains rollback source.
- Any panel writes first only on non-production node/inbound.
- Проверить Anywhere Proxy и Hiddify.

### Этап 5: Production cutover

Только после всех предыдущих фаз:

- final backup;
- latest delta import;
- narrow window;
- old `balagan-sub` and old bot DB untouched for rollback;
- monitor subscription refresh, payment webhooks, admin grants, panel state.

## Как избежать потери оплат и active subscriptions

- Не infer active access только из payment rows.
- Treat 3x-ui expiry/enabled и `balagan-sub` token/UUID как access source of truth.
- Preserve `sub_token` exactly.
- Preserve UUIDs exactly unless explicit tested reissue.
- Import payments as history; do not replay provider calls.
- Keep `telegram_charge_id` uniqueness.
- Enable webhook idempotency before live webhooks.
- Во время cutover only one system processes each provider event.
- Запускать post-import reconciliation до production writes.

## Что нельзя мигрировать в Git

- Real `.env`.
- Bot tokens.
- YooKassa/Crypto Bot secrets.
- Payment provider tokens.
- 3x-ui/Marzban passwords.
- Reality params/secrets.
- MTProto secrets.
- SQLite/Postgres DB dumps.
- 3x-ui DB dumps.
- Full customer subscription URLs.
- SSH keys.

## Критерии приемки

- 100% active users имеют mapped `telegram_id`, `sub_token`, UUID, expiry, enabled state.
- 0 active users lose access during staging simulation.
- 0 duplicate active subscriptions for same Telegram id/token.
- Новый generated subscription output matches old production output for samples.
- Payment history imports without idempotency conflicts.
- Live payment webhooks disabled until controlled switch.
- Откат может восстановить old bot и old `balagan-sub`.


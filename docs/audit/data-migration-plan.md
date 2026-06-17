# Data Migration Plan

Date: 2026-06-17

This is a plan only. No real user data, subscriptions, payments, Xray, 3x-ui, ports, or production configs were changed.

## Data Sources

### BALAGAN Bot SQLite

Default runtime location:

- Container path: `/data/bot.db`
- Host-mounted from root compose: `./data:/data`
- Config key: `DATABASE_URL`

Tables:

- `users`
  - `id`: internal integer id.
  - `telegram_id`: unique Telegram id, primary external user identity.
  - `username`: Telegram username.
  - `full_name`: Telegram display name.
  - `marzban_username`: historical/provisioning identifier, usually `tg_<telegram_id>`.
  - `sub_token`: 3x-ui/balagan-sub subscription token.
  - `created_at`: creation timestamp.
- `payments`
  - `id`: internal payment id.
  - `user_id`: FK to `users`.
  - `tariff_id`: BALAGAN tariff id (`m1`, `m3`, `m12`).
  - `amount_kopecks`: paid amount.
  - `currency`: default `RUB`.
  - `days`: subscription extension days.
  - `telegram_charge_id`: Telegram payment idempotency key.
  - `provider_charge_id`: provider charge id when present.
  - `created_at`: payment timestamp.

### BALAGAN balagan-sub SQLite

Default runtime location:

- Container path: `/app/data/balagan.db`
- Config key: `DB_FILE`

Tables:

- `users`
  - `token`: subscription URL token, primary key.
  - `name`: display/internal user label.
  - `uuid`: VLESS UUID for legacy/default node.
  - `remark`: subscription link remark.
  - `enabled`: access flag.
  - `created_at`, `updated_at`: epoch ms.
- `user_nodes`
  - `token`: FK to `users.token`.
  - `node_id`: node code, for example `nl` or `de`.
  - `uuid`: per-node client UUID.
  - `remark`: node/user link remark.
  - `enabled`: per-node access flag.
  - `created_at`, `updated_at`: epoch ms.
- `audit_log`
  - `id`: audit row id.
  - `ts`: epoch ms.
  - `op`: operation name.
  - `token`: affected token.
  - `changes`: JSON payload.
  - `client_ip`: requester IP.

### 3x-ui Panel DB

Referenced by BALAGAN maintenance scripts:

- `/var/lib/docker/volumes/3xui_db/_data/x-ui.db`

Read-only fields used by current validators:

- client email / Telegram id label.
- client UUID.
- `sub_id`.
- `limit_ip`.
- `expiry_time`.
- `enable`.
- inbound id.
- flow/security metadata.

This DB is production-critical. It must only be read from a backup or read-only mount during migration planning.

### StuffNET PostgreSQL

Target-style schema from Alembic/models:

- `users`: Telegram identity, admin flag, wallet balance, referral state.
- `plans`: tariff plan definitions.
- `subscriptions`: status, protocol, tariff snapshots, price/duration snapshots, device limits, expiry/reminder timestamps, default node code.
- `payments`: payment type, provider, status, amount/currency, provider payment id, idempotence key, confirmation URL, raw payload, paid timestamp.
- `webhook_events`: provider webhook idempotency/audit.
- `balance_transactions`: auditable wallet ledger.
- `vpn_nodes`: node metadata, host/base URL, active/capacity/protocol state, panel settings.
- `vpn_clients`: user/subscription/node client records, external UUID, inbound id, email label, access URL, status.
- `subscription_devices`: per-subscription device records.
- `panel_accounts`: panel-level account payloads and config payloads.
- `device_migrations`: device migration audit.
- `referral_rewards`: referral rewards.

## User Data Inventory

User data present or inferred:

- Telegram id.
- Telegram username.
- First/full name.
- Admin status.
- Referral code/referrer in StuffNET target.
- Wallet balance in StuffNET target.
- Payments and provider identifiers.
- Active subscription token.
- Subscription expiry.
- VLESS UUID / WireGuard peer identifiers.
- Device names and device count in StuffNET target.
- Panel account metadata and generated access URLs.
- Audit logs and webhook payloads.

Do not export raw access URLs, full subscription URLs, provider payloads, or panel credentials into Git.

## Identity Mapping

Canonical user key:

- `telegram_id`.

Secondary keys:

- BALAGAN `users.id` maps only within old bot DB.
- BALAGAN `users.sub_token` maps to balagan-sub `users.token` and 3x-ui `subId`.
- BALAGAN `marzban_username` or 3x-ui email label maps to generated labels such as `tg_<telegram_id>`.
- StuffNET `users.id` will be new internal id.

Required mapping table for migration dry-run:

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

## Subscription Mapping

BALAGAN currently represents subscription state across:

- bot DB `users.sub_token`;
- bot DB payment history;
- 3x-ui expiry/enabled state;
- balagan-sub token/UUID/node rows.

Target subscription row should be created from panel/subscription reality, not only payment history:

- `user_id`: mapped target user.
- `status`: active when 3x-ui enabled and expiry is in future or unlimited; expired when expiry is past; disabled when panel/balagan-sub disabled.
- `protocol`: `vless` for current BALAGAN production.
- `tariff_code`: map from latest payment where reliable, otherwise use `legacy-import`.
- `tariff_title_snapshot`: legacy title or inferred BALAGAN tariff.
- `price_snapshot_rub`: from latest payment if reliable, otherwise `0` or imported placeholder flagged for review.
- `duration_days_snapshot`: from latest payment if reliable.
- `device_limit`: current default is 2 in BALAGAN 3x-ui client logic; verify actual panel `limit_ip`.
- `default_node_code`: `nl` unless user has verified `de` node.
- `started_at`: best effort from first payment or old `created_at`.
- `expiry_at`: from 3x-ui `expiry_time` as source of truth.

Do not shorten active subscriptions if payment history is incomplete. Panel expiry wins during initial import.

## Payment Mapping

BALAGAN payment rows should be imported as historical payments:

- `user_id`: mapped user id.
- `payment_type`: `subscription_purchase` or legacy equivalent.
- `provider`: `telegram_payments`.
- `status`: `succeeded` when row exists from successful payment handler.
- `amount`: `amount_kopecks / 100`.
- `currency`: old `currency`.
- `provider_payment_id`: old `provider_charge_id` if present.
- `idempotence_key`: stable derived key, for example `telegram:<telegram_charge_id>`.
- `raw_payload_json`: minimal JSON with old ids only, no secrets.
- `paid_at`: old `created_at`.
- `plan_id`: mapped only when tariff confidently matches target plan.

Telegram charge IDs must remain unique. Do not create new live provider charges during migration.

## Node and Access Mapping

For each active `sub_token`:

1. Read bot user row.
2. Read balagan-sub `users` row by token.
3. Read balagan-sub `user_nodes` rows by token.
4. Read 3x-ui client by `subId` or UUID/email label from a backup.
5. Verify:
   - token equality;
   - UUID equality for NL/default node;
   - enabled flag;
   - expiry;
   - inbound id;
   - generated subscription contains expected VLESS link(s).
6. Create target:
   - `subscription`;
   - `subscription_device` for primary access;
   - `panel_account` or `vpn_client` with old UUID/subId metadata.

Do not call panel write APIs during import. The first migration must be metadata import only.

## Migration Phases

### Phase 0: Backup and Freeze

- Freeze production writes except normal customer payments if business cannot pause them.
- Record exact freeze window.
- Back up bot DB, balagan-sub DB, 3x-ui DB, Xray config, 3x-ui config, `.env` files, compose files.
- Record container versions/image IDs.

### Phase 1: Read-Only Inventory

- Produce counts:
  - bot users;
  - bot users with `sub_token`;
  - bot payments;
  - balagan-sub users;
  - balagan-sub user_nodes by node;
  - 3x-ui clients by inbound;
  - active/expired/disabled clients.
- Produce mismatch report:
  - bot token missing in balagan-sub;
  - balagan-sub token missing in bot;
  - token missing in 3x-ui;
  - UUID mismatch;
  - expiry mismatch;
  - enabled mismatch;
  - duplicate Telegram ids or duplicate tokens.

### Phase 2: Staging Import

- Restore backups to staging.
- Run import scripts against staging only.
- Do not include real provider tokens.
- Do not call production Telegram, YooKassa, Crypto Bot, 3x-ui, or Xray write endpoints.
- Generate target Postgres data.
- Compare row counts and per-user access output.

### Phase 3: Dual-Read Validation

- For sample users:
  - old `/sub/<token>` output;
  - new subscription service output;
  - decoded VLESS links;
  - expected profile title;
  - node list.
- Verify the new system can answer bot "my VPN" views without changing panel state.

### Phase 4: Controlled Pilot

- Use test users only.
- Keep old balagan-sub as rollback source.
- If any panel writes are needed, write to non-production node/inbound first.
- Validate customer apps: Anywhere Proxy and Hiddify.

### Phase 5: Production Cutover

Only after all previous phases pass:

- Create final backup.
- Import latest delta.
- Switch bot to new backend in a narrow window.
- Keep old balagan-sub and old bot DB untouched for rollback.
- Monitor subscription refresh, payment webhooks, admin grants, and panel state.

## Avoiding Loss of Payments and Active Subscriptions

- Never infer active access solely from payment rows.
- Treat 3x-ui expiry/enabled and balagan-sub token/UUID as access source of truth.
- Preserve `sub_token` values exactly.
- Preserve UUIDs exactly unless an explicit, tested panel reissue is performed.
- Import payments as history; do not replay payment provider calls.
- Keep `telegram_charge_id` uniqueness.
- Keep webhook idempotency in the new billing service before enabling live webhooks.
- During cutover, disable duplicate webhook endpoints or ensure only one system processes each provider event.
- Run post-import reconciliation before letting bot grants/extensions write to production.

## Data That Must Not Be Migrated into Git

- Real `.env` files.
- Bot tokens.
- YooKassa/Crypto Bot secrets.
- Payment provider tokens.
- 3x-ui or Marzban passwords.
- Reality private/public operational params when they are not already safe examples.
- MTProto secrets.
- SQLite/Postgres DB dumps.
- 3x-ui DB dumps.
- Full customer subscription URLs.
- SSH keys.

## Acceptance Criteria

- 100% of active users have mapped `telegram_id`, `sub_token`, UUID, expiry, and enabled state.
- 0 active users lose access during staging simulation.
- 0 duplicate active subscriptions are created for the same Telegram id/token pair.
- New generated subscription output matches old production output for sampled users.
- Payment history imports without idempotency conflicts.
- Live payment webhooks are disabled until a controlled switch.
- Rollback can restore old bot + old balagan-sub without data loss.


# Rollback Plan

Date: 2026-06-17

This plan defines rollback points for a future migration. It does not perform backup, restore, deployment, production edits, Xray/3x-ui edits, user edits, subscription edits, or port edits.

## Rollback Principles

- Old production remains the source of truth until the new platform passes staging, pilot, and cutover checks.
- A rollback point is required before any action that can change users, payments, subscriptions, Xray, 3x-ui, ports, or production configs.
- Rollback must restore user access first, then billing/admin convenience features.
- Never delete old DBs, old containers, old `.env` files, or old subscription service until the rollback window is closed.

## Required Backups Before Migration

### Application Data

- BALAGAN bot SQLite:
  - `/data/bot.db` inside container;
  - host-mounted `./data/bot.db` from production deployment path.
- balagan-sub SQLite:
  - `/app/data/balagan.db` inside subscription service;
  - host-mounted `balagan-sub/app/data/balagan.db` or equivalent production path.
- 3x-ui DB:
  - `/var/lib/docker/volumes/3xui_db/_data/x-ui.db`.
- Any legacy Marzban DB/config if still installed.
- StuffNET/new platform Postgres dump before and after import.

### Configuration

- Production `.env` files for bot and balagan-sub.
- Docker compose files.
- Current Docker image IDs/tags.
- 3x-ui config and panel DB.
- Xray config files and inbound definitions.
- Caddy/Nginx configs.
- Firewall/security group rules.
- Systemd unit files if used.
- Cron jobs and maintenance scripts.

### Operational State

- Current running containers and ports.
- Current DNS/reverse proxy routing.
- Current subscription endpoint behavior for sample users.
- Current payment webhook endpoint configuration in provider dashboards.
- Current Telegram webhook URL or polling mode.

## Backup Rules

- Store backups outside the repository.
- Encrypt backups or restrict OS permissions.
- Check restore viability, not just backup command success.
- Record timestamps in UTC and Moscow time.
- Record Git commit hashes of old and new deployments.
- Do not print secrets or full subscription URLs in logs.

## What Must Not Change Without Rollback Point

- Xray inbound ports, tags, Reality params, routing, or firewall.
- 3x-ui users, UUIDs, `subId`, expiry, enabled flags, inbound IDs, or limits.
- balagan-sub `users` and `user_nodes`.
- Bot SQLite `users.sub_token`.
- Payment provider webhook URLs.
- Telegram bot token or webhook URL.
- Production `.env` values.
- Public subscription URL host/port/path.
- DNS records.
- Docker volumes.

## Rollback Scenarios

### Scenario 1: New Bot Fails, Old Access Still Works

Symptoms:

- Bot errors or wrong UI.
- Existing subscription URLs still refresh.
- 3x-ui/balagan-sub unchanged.

Rollback:

1. Stop new bot container.
2. Start old `vpn_bot` image/container with old `.env`.
3. Point Telegram webhook/polling back to old bot mode.
4. Confirm `/start`, "Мой VPN", admin get-link, and payment flow.

Validation:

- Existing users can fetch old `:2097/sub/<token>`.
- No duplicate payment handling occurred.
- Admin commands show expected old DB state.

### Scenario 2: New Subscription Service Emits Bad Links

Symptoms:

- Client apps fail to refresh.
- Decoded VLESS output misses `pbk`, `sid`, `flow`, host, port, or node.
- New service returns wrong profile title or empty links.

Rollback:

1. Route subscription traffic back to old balagan-sub on `:2097`.
2. Stop new subscription service writes.
3. Restore old balagan-sub DB from pre-cutover backup only if old DB was changed.
4. Verify old `/sub/<token>` output for sample active users.

Validation:

- HTTP `200` from old `/sub/<token>`.
- Decoded subscription contains expected VLESS links.
- Anywhere Proxy and Hiddify refresh successfully for sample users.

### Scenario 3: Panel State Was Changed Incorrectly

Symptoms:

- Users disabled unexpectedly.
- UUID/subId mismatch.
- Expiry shortened.
- Inbound/client count changed unexpectedly.

Rollback:

1. Stop all new provisioning jobs immediately.
2. Disable new bot/admin write paths.
3. Restore 3x-ui DB from pre-change backup if panel supports safe restore and downtime is approved.
4. If full DB restore is too risky, apply targeted restore from backup inventory:
   - re-enable affected clients;
   - restore old UUID/subId;
   - restore old expiry;
   - restore inbound association.
5. Restore balagan-sub DB if token/UUID rows were changed.

Validation:

- Affected users have matching bot token, balagan-sub token, 3x-ui `subId`, and UUID.
- Generated subscription includes expected node UUIDs.
- Users regain access in client apps.

### Scenario 4: Payment Webhook Double-Processes or Fails

Symptoms:

- Balance/payment duplicated.
- Subscription extended twice.
- Paid user not extended.
- Provider retries webhooks.

Rollback:

1. Disable new payment webhook endpoint at reverse proxy/provider dashboard.
2. Re-enable old payment path if it was disabled.
3. Freeze admin financial grants except emergency manual fixes.
4. Reconcile provider dashboard vs DB:
   - Telegram charge id;
   - provider payment id;
   - idempotence key;
   - subscription extension days.
5. Apply compensating ledger entries in new DB only after audit.

Validation:

- Each provider payment maps to exactly one successful internal payment.
- Active paid subscriptions have correct expiry.
- No unpaid access is granted except documented manual grants.

### Scenario 5: Database Migration Corrupts Target Only

Symptoms:

- New Postgres data wrong.
- Old production DBs untouched.

Rollback:

1. Drop or quarantine target Postgres database.
2. Restore from pre-import target backup or rerun import from source backups.
3. Keep old production live.

Validation:

- Old bot and balagan-sub continue working.
- New import passes reconciliation before any further cutover attempt.

## User Access Verification Checklist

For each sampled active user:

- Bot DB has `telegram_id`.
- Bot DB has `sub_token`.
- balagan-sub has same token.
- balagan-sub has expected node rows.
- 3x-ui has matching `subId`.
- 3x-ui UUID matches balagan-sub UUID for the node.
- 3x-ui client is enabled.
- 3x-ui expiry is not earlier than expected.
- `/sub/<token>` returns `200`.
- Decoded subscription has VLESS links.
- Link host/port/Reality params match expected node.
- Client app refresh works.

Sample groups:

- New active paid user.
- Long-term active paid user.
- Recently renewed user.
- Expired user.
- Disabled user.
- Test user with NL+DE if present.
- User with missing or suspicious payment history.

## Rollback Acceptance Criteria

Rollback is successful when:

- Existing active users can refresh old production subscription URL.
- At least sampled active users can connect through client apps.
- Old bot can show "Мой VPN" and payment/admin state.
- No new system is processing live payment webhooks.
- No new provisioning job is writing to panel state.
- Reconciliation report shows no additional active-user loss after rollback.

## Post-Rollback Actions

- Preserve failed migration logs and DB snapshots for analysis.
- Do not retry cutover until root cause is documented.
- Add a regression test or reconciliation check for the failure mode.
- Rotate secrets only if they were exposed during incident handling.
- Communicate only operationally necessary user-facing instructions; do not expose internal URLs, tokens, or panel details.


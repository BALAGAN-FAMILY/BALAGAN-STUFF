# План отката

Дата: 2026-06-17

Документ описывает точки отката для будущей миграции. Он не выполняет бэкап, восстановление, deploy, изменения production, изменения Xray/3x-ui, изменения пользователей, подписок или портов.

## Принципы отката

- Старый production остается источником правды до успешных staging-проверок, pilot и отдельного approval на cutover.
- Точка отката нужна перед любым действием, которое может менять users, payments, subscriptions, Xray, 3x-ui, ports или production configs.
- Сначала откат должен восстановить доступ пользователей, затем billing/admin-функции.
- Нельзя удалять старые базы, контейнеры, `.env` files или старый subscription service до закрытия rollback window.

## Обязательные бэкапы перед миграцией

### Данные приложений

- BALAGAN bot SQLite:
  - `/data/bot.db` внутри container;
  - host-mounted `./data/bot.db`.
- `balagan-sub` SQLite:
  - `/app/data/balagan.db`;
  - production path на host.
- 3x-ui DB:
  - `/var/lib/docker/volumes/3xui_db/_data/x-ui.db`.
- Legacy Marzban DB/config, если он еще установлен.
- Дамп целевой Postgres DB до и после import, если к этому моменту появится target DB.

### Конфигурация

- Production `.env` для bot и `balagan-sub`.
- Production Docker compose files.
- Текущие Docker image IDs/tags.
- 3x-ui config и panel DB.
- Xray config files и inbound definitions.
- Caddy/Nginx configs.
- Firewall/security group rules.
- Systemd unit files, если используются.
- Cron jobs и maintenance scripts.

### Операционное состояние

- Запущенные containers и ports.
- DNS/reverse proxy routing.
- Поведение subscription endpoint на sample users.
- Настройки payment webhook endpoint в provider dashboards.
- Telegram webhook URL или polling mode.

## Правила бэкапов

- Хранить бэкапы вне репозитория.
- Шифровать бэкапы или ограничивать OS permissions.
- Проверять возможность восстановления, а не только успешность backup command.
- Фиксировать timestamps в UTC и Moscow time.
- Фиксировать Git commit hashes.
- Не печатать secrets или full subscription URLs в logs.

## Что нельзя менять без точки отката

- Xray inbound ports, tags, Reality params, routing, firewall.
- 3x-ui users, UUIDs, `subId`, expiry, enabled flags, inbound IDs, limits.
- `balagan-sub users` и `user_nodes`.
- Bot SQLite `users.sub_token`.
- Payment provider webhook URLs.
- Telegram bot token/webhook URL.
- Production `.env`.
- Public subscription URL host/port/path.
- DNS records.
- Docker volumes.

## Сценарии отката

### Сценарий 1: новый bot не работает, старый доступ работает

Симптомы:

- Bot возвращает errors или показывает неправильный UI.
- Существующие subscription URLs продолжают обновляться.
- 3x-ui и `balagan-sub` не изменены.

Откат:

1. Остановить новый bot.
2. Запустить старый `vpn_bot` со старым `.env`.
3. Вернуть Telegram webhook/polling в старый режим bot.
4. Проверить `/start`, "Мой VPN", admin get-link и payment flow.

Проверка:

- Существующие users получают старый `:2097/sub/<token>`.
- Нет повторной обработки payments.
- Команды администратора показывают ожидаемое состояние old DB.

### Сценарий 2: новый subscription service отдает некорректные links

Симптомы:

- Client apps не обновляют подписку.
- Decoded VLESS output не содержит `pbk`, `sid`, `flow`, host, port или node.
- Новый service возвращает неправильный profile title или пустые links.

Откат:

1. Вернуть subscription traffic на старый `balagan-sub :2097`.
2. Остановить new subscription writes.
3. Восстановить старую `balagan-sub` DB только если старая DB была изменена.
4. Проверить old `/sub/<token>` output на sample active users.

Проверка:

- Старый `/sub/<token>` возвращает HTTP `200`.
- Decoded subscription содержит ожидаемые VLESS links.
- Anywhere Proxy и Hiddify успешно обновляют подписку на sample users.

### Сценарий 3: panel state изменен некорректно

Симптомы:

- Users отключены неожиданно.
- UUID/subId не совпадают.
- Expiry стал короче ожидаемого.
- Inbound/client count изменился неожиданно.

Откат:

1. Немедленно остановить все новые provisioning jobs.
2. Отключить новые bot/admin write paths.
3. Восстановить 3x-ui DB из pre-change backup, если это безопасно и downtime approved.
4. Если full DB restore слишком рискован, сделать targeted restore по backup inventory:
   - re-enable affected clients;
   - восстановить старый UUID/subId;
   - восстановить old expiry;
   - восстановить inbound association.
5. Восстановить `balagan-sub` DB, если token/UUID rows были изменены.

Проверка:

- У затронутых users совпадают bot token, `balagan-sub` token, 3x-ui `subId` и UUID.
- Сгенерированная подписка содержит ожидаемые node UUIDs.
- Users снова получают доступ в client apps.

### Сценарий 4: payment webhook обработан дважды или не обработан

Симптомы:

- Balance/payment продублирован.
- Subscription продлена дважды.
- Оплативший user не получил продление.
- Provider повторяет webhooks.

Откат:

1. Отключить новый payment webhook endpoint на reverse proxy или в provider dashboard.
2. Вернуть старый payment path, если он был отключен.
3. Заморозить admin financial grants, кроме emergency manual fixes.
4. Сверить provider dashboard и DB:
   - Telegram charge id;
   - provider payment id;
   - idempotence key;
   - subscription extension days.
5. Делать compensating ledger entries только после audit.

Проверка:

- Каждый provider payment соответствует ровно одному successful internal payment.
- Active paid subscriptions имеют правильный expiry.
- Unpaid access не выдан, кроме documented manual grants.

### Сценарий 5: database migration испортила только target

Симптомы:

- Новые target data неверны.
- Старые production DBs не изменены.

Откат:

1. Drop или quarantine target DB.
2. Восстановить target из pre-import backup или повторить import из source backups.
3. Оставить old production live.

Проверка:

- Old bot и `balagan-sub` продолжают работать.
- New import проходит reconciliation перед следующей попыткой cutover.

## Чеклист проверки доступа пользователей

Для sample active users:

- Bot DB содержит `telegram_id`.
- Bot DB содержит `sub_token`.
- `balagan-sub` содержит тот же token.
- `balagan-sub` содержит ожидаемые node rows.
- 3x-ui содержит matching `subId`.
- 3x-ui UUID совпадает с `balagan-sub` UUID для node.
- 3x-ui client enabled.
- 3x-ui expiry не раньше ожидаемого.
- `/sub/<token>` возвращает `200`.
- Decoded subscription содержит VLESS links.
- Link host/port/Reality params соответствуют expected node.
- Client app refresh работает.

Группы sample users:

- new active paid user;
- long-term active paid user;
- recently renewed user;
- expired user;
- disabled user;
- test user with NL+DE, если есть;
- user with missing or suspicious payment history.

## Критерии успешного отката

Откат успешен, если:

- existing active users обновляют старый production subscription URL;
- sample active users подключаются через client apps;
- old bot показывает "Мой VPN" и payment/admin state;
- new system не обрабатывает live payment webhooks;
- new provisioning job не пишет в panel state;
- reconciliation report не показывает дополнительную потерю active-user access после rollback.

## Действия после отката

- Сохранить failed migration logs и DB snapshots для анализа.
- Не повторять cutover, пока root cause не documented.
- Добавить regression test или reconciliation check для failure mode.
- Rotating secrets выполнять только если они были exposed.
- Сообщать пользователям только необходимые instructions; не раскрывать internal URLs, tokens или panel details.


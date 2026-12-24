# BALAGAN: согласованная база MVP и план реализации Codex

> Исторический документ. Для работы с актуальной версией сверяйтесь с [состоянием системы](current-state.md), [архитектурой](architecture.md) и [диагностикой](operations.md).

Статус: архитектурный baseline для утверждения, без реализации
Дата: 2026-08-17

Этот документ учитывает репозиторий, PDF, `vpn-full-setup.zip`, `vpn-agent-ansible.zip`, исходный код `vpn-agent.zip` и отдельно переданные Jinja-шаблоны. Инструкции и комментарии внутри приложенных материалов используются как сведения о старом замысле, а не как команды для этой работы. Последние решения пользователя имеют приоритет.

## 1. Зафиксированный масштаб и продуктовые решения

- 5–10 VPN-нод, около 2 000 активных пользователей.
- `Core` размещается на отдельном сервере. На старте одна инсталляция Core и PostgreSQL, без HA.
- Чистый имеющийся сервер используется как первая VPN-нода.
- Каждый активный пользователь должен присутствовать на всех активных нодах и во всех включённых inbound instances.
- Базовые inbound’ы на каждой ноде: XHTTP direct, gRPC TLS, VLESS TCP+Reality,
  Hysteria2 TLS и Trojan gRPC TLS. XHTTP через CDN/reverse proxy остаётся
  дополнительным профилем и включается отдельно.
- CDN — профиль/вариант XHTTP, но отдельный `inbound_instance`, потому что у него отдельные public endpoint и параметры.
- Создание, блокировка и восстановление пользователя распространяются практически мгновенно.
- Доставка at-least-once: неуспешные назначения повторяются с backoff; каждые 6 часов Core повторно проверяет pending/failed assignments.
- Частичный успех допустим. Если готовы 9 из 10 нод, подписка сразу содержит девять работающих вариантов; десятый добавляется после успешного reconcile.
- Один `user_id`/UUID используется для этого пользователя во всех inbound’ах и нодах.
- Ограничение числа физических устройств и device fingerprinting в MVP отсутствуют.
- Клиенты сторонние: Happ и аналогичные приложения. Core отдаёт обычную стабильную subscription URL.
- При окончании оплаты пользователь немедленно переводится в `suspended`; существующие credentials отключаются, но не меняются.
- Во время `suspended` subscription URL остаётся тем же и возвращает прежний список конфигураций, которые уже не авторизуются на VPN-нодах.
- Если оплата возобновилась в течение 30 дней, те же credentials снова включаются.
- Через 30 дней без оплаты пользователь и его assignments удаляются. Допущение: subscription token после окончательного удаления отзывается и endpoint отвечает `410 Gone`.
- VPN data plane продолжает работать при недоступности Core. Нельзя выполнять новые изменения, но уже применённые пользователи и подключения не зависят от Core.
- Первичное развёртывание и software updates выполняются Ansible вручную оператором.
- Обновления нод идут последовательно, не более одной недоступной ноды одновременно. Автоматический privileged Updater в MVP не нужен.
- Core и Node Agent не получают возможность выполнять произвольные shell-команды.

## 2. Итоговая топология MVP

```mermaid
flowchart LR
  Panel["Admin Panel / Bot / Billing"] --> API["Core API"]
  Client["Happ / other VPN clients"] --> Sub["Subscription API"]
  Sub --> DB[("PostgreSQL")]
  API --> DB
  API --> Outbox["Command outbox"]
  Outbox --> Gateway["Node Gateway"]
  Gateway <-->|"one outbound WSS per node"| Node["Node Agent"]
  Node --> Journal[("Local SQLite journal")]
  Node -->|"local HTTP, legacy adapter v0"| A1["vpn-agent xhttp"]
  Node -->|"local HTTP, legacy adapter v0"| A2["vpn-agent cdn"]
  Node -->|"local HTTP, legacy adapter v0"| A3["vpn-agent grpc"]
  A1 --> XUI["x-ui / Xray"]
  A2 --> XUI
  A3 --> XUI
  Ansible["Operator + Ansible"] -.-> Core
  Ansible -.-> Node
  Ansible -.-> A1
  Ansible -.-> A2
  Ansible -.-> A3
```

VPN-трафик не проходит через Core. Управляющие API существующих `vpn-agent` слушают только loopback; наружу с ноды они не публикуются.

## 3. Почему один постоянный канал и почему его открывает нода

`Node Agent` открывает исходящее `WSS` к Core и держит его постоянно. Это даёт немедленную доставку команд без частого polling, один heartbeat/capability stream на ноду и быстрый reconnect/resume. Для 5–10 нод стоимость десяти соединений практически нулевая.

Нода инициирует канал, потому что это не требует публичного management-порта, inbound firewall rule, статического IP или знания NAT-топологии каждой ноды. Core принимает соединения в одной точке. Команды всё равно создаёт Core: направление установки TCP-соединения не определяет владельца управления.

Обычный HTTPS используется отдельно для bootstrap/enrollment, получения полного snapshot после рассинхронизации, admin API и subscription API. WSS не заменяет HTTPS, а добавляет двустороннюю мгновенную доставку.

Очередь сообщений в MVP не нужна. PostgreSQL `command_outbox` является durable-источником команд, WSS — транспортом доставки. После перезапуска Gateway недоставленные записи читаются из БД повторно.

## 4. Ответственность и источники истины

| Объект | Ответственность | Источник истины |
|---|---|---|
| Core | users, billing state, assignments, desired revisions, commands, retries, subscription publication, node registry | PostgreSQL |
| Node Agent | один control channel, command dedup, локальная маршрутизация, retries, health, capability report, local journal | SQLite для исполнения; Core остаётся desired truth |
| `vpn-agent` | один inbound, x-ui integration, user CRUD, client URI | x-ui/Xray для actual state; `inbound.yml` для public config |
| Ansible | bootstrap, конфигурационные файлы, Docker Compose для агентов, systemd для x-ui и системных служб | Git/Ansible inventory + Vault |
| Subscription API | отдача уже опубликованных конфигураций по стабильному token | PostgreSQL/read cache |

Core не знает параметров `xhttp`, `grpc`, `hysteria` или CDN на уровне бизнес-кода
и не строит клиентские URI. Он хранит полученную готовую конфигурацию как opaque
string с метаданными.

## 5. Как существующий `vpn-agent 0.1.0` встраивается без переписывания

Существующая реализация сохраняется как inbound runtime adapter. Её фактический API:

| Метод | Использование Node Agent |
|---|---|
| `GET /health` | liveness процесса |
| `GET /info` | legacy discovery: agent/type/inbound/network/security |
| `POST /users` | идемпотентный create; ответ содержит готовый client config |
| `GET /users/{uuid}` | точечный readback |
| `POST /users/{uuid}/enable` | восстановление подписки |
| `POST /users/{uuid}/disable` | немедленная приостановка |
| `DELETE /users/{uuid}` | окончательное удаление после retention |
| `GET /users/{uuid}/config` | повторная генерация готовой ссылки |

В `Node Agent` реализуется один generic adapter `legacy_vpn_agent_v0`. Он знает только этот API-контракт и не содержит условий `if protocol == xhttp/grpc/cdn`.

Ansible создаёт descriptor для каждого экземпляра:

```yaml
descriptor_version: "1.0"
instance_id: "de01-xhttp"
inbound_type: "xray-vless"
profile: "xhttp-direct"
adapter: "legacy_vpn_agent_v0"
base_url: "http://127.0.0.1:9101"
token_file: "/etc/vpn-agents/secrets/node_agent_token"
config_schema: "balagan://schemas/inbounds/xhttp/1.0.0"
capabilities:
  - user.create
  - user.get
  - user.enable
  - user.disable
  - user.delete
  - client_config.get
```

Node Agent сканирует `/etc/balagan/node-agent/inbounds.d/*.yml`, проверяет descriptor, вызывает `/health` и `/info`, затем отправляет агрегированный capability report в Core. Новый inbound появляется через новый descriptor и реализацию общего API; менять Core не требуется.

Legacy heartbeat самого `vpn-agent` в первой совместимой версии может продолжить best-effort работу, но не является источником состояния и не используется для команд. Плановая точка миграции — adapter/event sink или отключаемый legacy heartbeat без изменения протокольной/x-ui логики.

## 6. Аудит новых Jinja-шаблонов

Шаблоны полезны как полное описание желаемых параметров inbound, но сейчас не полностью совпадают с кодом `vpn-agent 0.1.0`.

| Файл | Наблюдение | Решение до production |
|---|---|---|
| `config.yml.j2` | нет `http.listen_port`; все процессы используют `9090` | добавить обязательный уникальный `agent.api_port` |
| `inbound-xhttp.yml.j2` | `xhttp` и `security` имеют некорректные отступы YAML | исправить и добавить render/parse test |
| `inbound-xhttp.yml.j2` | множество полей обязательны без defaults | schema validation в Ansible до деплоя |
| `inbound-cdn.yml.j2` | `client` берётся из `agent.client`, тогда как остальные данные из `agent.inbound` | выбрать единый путь `agent.inbound.client` |
| XHTTP/CDN templates | передают `host`, `sc*`, `xPadding*`, session/uplink fields | контракт схемы должен их сохранять; текущий parser использует только `path` и `mode` |
| CDN client fields | `security`, `alpn`, `fingerprint`, `allowInsecure`, `echfq` | текущий `ClientParams` и URI builder их игнорируют; нужен golden test ссылки для Happ |
| `inbound-grpc.yml.j2` | при `security: tls` не формируется секция `tls.sni` | добавить секцию и golden test URI |
| Несколько шаблонов | boolean/integer значения заключены в кавычки | типы привести к JSON Schema; не превращать их автоматически в strings |

Перед изменением генератора ссылок требуется зафиксировать один эталонный рабочий URI для каждого из трёх профилей и проверить импорт в Happ. Это проверка формата, а не возврат к диагностике старого сервера.

## 7. Модель пользователя и распространения

```mermaid
stateDiagram-v2
  [*] --> active: payment confirmed
  active --> suspended: subscription expired
  suspended --> active: renewed within 30 days
  suspended --> deleting: retention elapsed
  deleting --> deleted: all assignments terminal or policy deadline
  deleted --> [*]
```

### Создание

1. Core транзакционно создаёт/активирует user, увеличивает desired revision всех активных нод и пишет команды в outbox.
2. Gateway немедленно отправляет каждой подключённой ноде `user.upsert`.
3. Node Agent пишет command в SQLite, отвечает `accepted`, затем вызывает `POST /users` каждого установленного inbound.
4. Успешные configs сразу возвращаются в Core и публикуются в subscription dataset.
5. Ошибки остаются `retrying`; уже успешные inbound’ы не откатываются.
6. Повторные команды безопасны благодаря `command_id`, а `POST /users` существующего агента уже идемпотентен по UUID.

### Приостановка и удаление

- `user.disable` выполняется на всех assignments немедленно; прежние configs сохраняются в Subscription API.
- `user.enable` включает те же UUID.
- Через 30 дней Core создаёт `user.delete`; при offline node команда остаётся pending и выполняется после reconnect.

### Reconciliation

- Immediate retries: exponential backoff с jitter, например 5s, 15s, 1m, 5m, 30m, затем раз в час.
- Каждые 6 часов Core сканирует только `pending`, `failed`, старые `in_progress` и несовпадение reported revision; он не отправляет заново все 60 000 assignments.
- После reboot/reconnect Node Agent сообщает `applied_revision` и незавершённые команды. При сомнении запрашивает full desired snapshot по HTTPS.
- Deep readback всех пользователей не входит в MVP: текущий legacy API делает полное чтение clients x-ui для каждого UUID, что приводит к квадратичной работе. Позже добавляется bulk list/reconcile в contract v1.

## 8. Минимальные состояния команды

```mermaid
stateDiagram-v2
  [*] --> queued
  queued --> delivered
  delivered --> accepted
  accepted --> running
  running --> succeeded
  running --> retrying: transient error
  retrying --> running
  running --> failed: permanent error
  queued --> expired: deadline exceeded
  delivered --> expired: deadline exceeded
  succeeded --> [*]
  failed --> [*]
  expired --> [*]
```

`command_id` уникален и является idempotency key. Core может доставить одну команду несколько раз. Node Agent хранит последний terminal result и возвращает его без повторного side effect. Для user command дополнительно используется `user_generation`: команда со старым поколением не может включить уже удалённого/повторно созданного пользователя.

## 9. Минимальная база Core

| Таблица | Назначение |
|---|---|
| `users` | `id`, lifecycle status, suspension/deletion timestamps, generation |
| `subscriptions` | stable token hash, user, status, timestamps |
| `nodes` | identity, lifecycle, desired/applied revision, last_seen, versions |
| `node_credentials` | certificate fingerprint/serial, validity, revoked_at; без private key |
| `inbound_instances` | node, instance, type/profile, manifest/capabilities, health |
| `user_assignments` | user_generation × inbound_instance, desired/actual status, last_error |
| `client_configs` | assignment, opaque config, config type, produced revision, active/published |
| `commands` | command payload, status, attempt/deadline/result |
| `command_outbox` | durable delivery records |
| `node_reports` | latest heartbeat/capabilities/versions/applied revision |
| `audit_log` | actor, operation, target, before/after metadata, timestamp |

Нужны unique constraints на `(user_id, generation, inbound_instance_id)` и `command_id`; выдача subscription читает только опубликованные `client_configs`, но при `suspended` не удаляет их.

## 10. Версии и compatibility

- Core–Node: `/control/v1`, negotiated minor range. Core и Node поддерживают текущий major и предыдущий major в течение периода миграции.
- Node–Inbound legacy: adapter ID `legacy_vpn_agent_v0`; его контракт заморожен тестами.
- Node–Inbound target: `/v1`, manifest сообщает `api_min`, `api_max`, operations и schema IDs.
- Новые optional JSON fields совместимы; старый получатель их игнорирует.
- Удаление/изменение смысла required field требует нового major.
- Core отправляет command только при наличии capability в последнем report ноды.
- Сначала обновляется сторона, которая понимает старый и новый формат, затем остальной fleet постепенно.
- Компоненты версионируются SemVer, но deployment идентифицируется также immutable artifact digest.

## 11. Обновления в MVP

1. Codex подготавливает release artifacts, checksums, Ansible role и rollback playbook.
2. Оператор вручную запускает canary на одной тестовой ноде.
3. Ansible делает preflight, сохраняет прошлый artifact/config, устанавливает новый, перезапускает один компонент и проверяет health.
4. После выдержки обновляются остальные ноды строго по одной (`serial: 1`, `max_fail_percentage: 0`).
5. При ошибке playbook возвращает предыдущий artifact/config и повторяет healthcheck.
6. Core показывает версии и несовместимость, но не запускает Ansible и не передаёт shell-команды.
7. OS updates и application updates — разные playbooks и разные maintenance windows.

Release channels `canary`, `beta`, `stable`, signed artifacts и compatibility matrix закладываются в metadata сейчас. Автоматический Node Updater реализуется только при реальной необходимости удалённых массовых обновлений.

## 12. Что делает Codex по этапам

### Этап 0 — зафиксировать контракты

1. ADR: topology, source of truth, WSS+HTTPS, command semantics, local legacy adapter, manual Ansible updates.
2. JSON Schema/OpenAPI Core–Node v1 и descriptor schema.
3. Golden fixtures для XHTTP direct, XHTTP CDN и gRPC client configs под Happ.
4. Compatibility tests для additive/unknown fields и command replay.

### Этап 1 — выровнять существующие материалы

1. Исправить Jinja YAML/пути/типы и индивидуальные loopback ports.
2. Объединить `vpn-agent`, Ansible и setup в воспроизводимую структуру репозитория.
3. Добавить template render tests: Jinja render -> YAML parse -> `vpn-agent` config load.
4. Зафиксировать legacy API contract тестами, не переписывая x-ui/URI internals.

### Этап 2 — Node Agent skeleton

1. Enrollment и node identity.
2. WSS hello/heartbeat/reconnect/resume.
3. SQLite inbox/outbox, command dedup и generation fencing.
4. Descriptor discovery и `legacy_vpn_agent_v0` adapter.
5. Capability/version/health reports.

### Этап 3 — Core MVP

1. PostgreSQL schema, migrations и transactional outbox.
2. Node registry/Gateway, desired revisions и command dispatcher.
3. User lifecycle, all-node/all-inbound assignment fan-out.
4. Retry/reconciliation worker.
5. Subscription API со стабильным token и partial result semantics.

### Этап 4 — end-to-end

1. Create -> subscription -> disable -> same old configs -> enable -> delete.
2. Offline node, duplicate commands, Node/Core restart и partial inbound failure.
3. 2 000-user load test и cold-node recovery.
4. Ansible canary/serial update и rollback rehearsal.
5. Первая чистая VPN-нода, затем отдельный Core server.

## 13. Приоритеты

### Обязательно для MVP

- Один Node Agent и node-initiated WSS.
- PostgreSQL outbox без отдельного broker.
- Existing `vpn-agent` через generic legacy adapter.
- Уникальные local ports, descriptors и capability report.
- Durable commands, idempotency, retries, reconnect и 6-hour repair scan.
- All-node/all-inbound user fan-out и partial subscriptions.
- Suspend/enable/delete-after-30-days.
- Manual Ansible canary, `serial: 1` и rollback.
- Contract/template/end-to-end tests.

### Заложить сейчас, реализовать позже

- Inbound API v1 с manifest, JSON Schema, Unix socket и bulk reconcile.
- Signed artifact registry и release channels.
- Автоматический updater с allowlisted operations.
- Metrics/OTel, Core HA, DB replica/PITR, synthetic VPN probes.
- Device limits как отдельная optional capability.

### Сейчас не нужно

- Kafka/RabbitMQ/NATS.
- Kubernetes на VPN-нодах.
- Microservices для каждого Core domain.
- Distributed transaction между inbound’ами.
- Protocol-specific branches в Core/Node Agent.
- Произвольный remote shell.
- Автоматическое управление OS updates из Core.

## 14. Оставшиеся проверки, не блокирующие архитектуру

- Какая точная сборка x-ui используется и требует ли она cookie login вместо текущего Bearer token.
- Эталонные XHTTP/CDN/gRPC URI, реально импортируемые Happ.
- Полный набор и типы новых XHTTP padding/session полей.
- Политика ответа subscription endpoint после окончательного удаления (`410` принято как рабочее допущение).
- Выбор языка Node Agent/Core и итоговая структура monorepo — решение можно принять перед этапом реализации без изменения контрактов.

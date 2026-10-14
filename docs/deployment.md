# Развёртывание BALAGAN

## Обязательная подготовка PostgreSQL после A03, 11 октября 2026

Core/Billing больше не используют `postgres` и не запускают Alembic при старте.
Перед новым релизом явно выполнить миграционные jobs с отдельными секретами;
затем запускать приложения с ограниченными `BALAGAN_*_DATABASE_URL`. Compose
не подставляет административный URL при отсутствии рабочего. Ansible требует
подтверждённую подготовку ролей/миграций и соответствующие переменные.
Инструкции: [database-role-isolation.md](database-role-isolation.md).
Актуальные production overrides и откат: [current-state.md](current-state.md).

## План rollout HWID-допуска (не выполнен)

Дополнение для тарифов 2/5/10 устройств: прежде чем разрешать покупку в боте,
применить обе миграции `0019` (Core) и `billing_0016` (Billing) на проверенной
копии БД и в согласованное окно на production, обновить Core и Billing, затем
бот. Сравнить число существующих строк до/после, убедиться, что у всех старых
обычных подписок Core/Billing лимит 5, у family лимит 3 и у существующих
Billing-подписок `legacy_pricing=true`. Проверить две старые ссылки (обычная и
региональная) на отображение `Устройств: x/5` и льготные 200/540/960 либо
300/810/1440 ₽, а новые canary-покупки — на лимиты 2/5/10 и отсутствие льготы.
Не смешивать новый бот со старым Billing: старый каталог не знает новые коды.
Миграции добавляют колонки; обратный откат приложения после начала новых покупок
небезопасен без отдельного плана данных. Этот rollout **не выполнялся**.

Это только порядок для отдельного согласованного deployment; код в репозитории
сам по себе действующие серверы не меняет. Перед выпуском нужны проверенный
backup Core PostgreSQL, снимки образов/Compose, тест миграции `0018` на копии
БД и окно наблюдения. `0018` добавляет поля, не удаляя старые данные.
Миграцию запускает отдельный миграционный job после `0017`; Core runtime
не имеет DDL-прав и не должен пытаться выполнить Alembic при старте.

До обновления включить `core_subscription_maintenance: true` в роли `core_tls`
и `node_agent_subscription_maintenance: true` в роли `node_web` на msk1,
применить Nginx-конфигурации и проверить `nginx -t`: оба публичных пути
должны возвращать `503`. Старый edge иначе продолжит отдавать конфиги без
HWID во время поэтапной замены. Пока флаги не сняты, подписки недоступны;
это запланированное окно обслуживания, а не прозрачный rolling update.

Затем обновить схему и Core, убедиться, что Core видит реплику msk1 через
`BALAGAN_CORE_SUBSCRIPTION_REPLICA_NODE_NAME=msk1`, и переключить на msk1
Node Agent вместе с subscription edge. На локальном, закрытом от клиентов
пути проверить онлайн-допуск WSS и canary; только после этого выключить оба
maintenance-флага, повторно применить Nginx и проверить публичные пути.
Пока новый edge не видит новый агент или Core, подписки отвечают `503` —
это намеренный fail-closed. Проверить
существующую подписку **с её уже известным HWID** либо использовать отдельную
временную canary-подписку: без HWID `428`, с HWID `200`, при четвёртом новом
HWID `423` и команды `user.disable`; после admin-unblock с очисткой устройств
снова `200`. Нельзя проверять боевые ссылки произвольным тестовым HWID:
это заняло бы слот или заблокировало подписку. Диагностика существующих
ссылок должна сравнивать Core digest и манифест edge без HTTP GET.

После canary обновить VPN Agent на нодах по одной и проверить, что новые и
обновляемые клиенты имеют `limitIp=0`; старые клиенты без upsert не меняются
самостоятельно. Массовый refresh возможен только после оценки нагрузки.
Отдельно проверять подтверждение `user.disable` всеми нодами: флаг в Core
не равен мгновенному отключению уже выданного URI. Откат Core на старый код
снова разрешил бы выдачу без HWID, поэтому простой rollback образа нарушает
новую политику; до принятия такого риска предпочтительнее оставить edge
закрытым и устранить неисправность нового пути.

Подписки со старым URL `/subscriptions/{token}` на Core и новым
`/subscription/{token}` требуют одинакового HWID-допуска. Внешние URL msk1
должны вести только к subscription edge; сайт-заглушка и x-ui не должны
обслуживать этот путь. При недоступном Core конфиг не выдаётся даже с ранее
зарегистрированным HWID. Уже сохранённый клиентом VPN URI при этом сам по
себе не исчезает: отключение credential на каждой ноде проверяется отдельно.

Перед открытием трафика проверить конфигурации Nginx и Uvicorn: пути
`/subscription/` и `/subscriptions/` с секретными токенами не должны попадать
в access log ни на Core, ни на msk1, включая HTTP→HTTPS redirect. Проверку
делать на временном canary-токене, не раскрывая боевые ссылки в логах.

## Refresh-задания администраторов, 30 сентября 2026

Core `balagan-refresh-core:ae8caef`, Billing
`balagan-refresh-billing:421572f` и обычный Telegram Bot
`balagan-refresh-telegram-bot:ae8caef` развёрнуты на Core VPS через
`release/compose.admin-refresh.yml` поверх прежних Compose-файлов.
Family Bot и PostgreSQL не пересоздавались. Перед миграцией Core `0016`
созданы и проверены дампы обеих БД в
`/opt/balagan/backups/admin-refresh-ae8caef-S2UAzH`.

В production Billing ранее уже была применена миграция `billing_0015`,
отсутствовавшая в исходной ветке. Первое переключение Billing поэтому не
стартовало; прежний образ был немедленно восстановлен. Ревизия добавлена в
репозиторий, новый образ `421572f` проверен на совпадение Alembic head с БД
и успешно запущен. Старые образы сохранены для отката. Core и Billing
отвечают `200`, три ноды подключены, число подписок до и после совпадает.
Массовый refresh при deployment не запускался: его запускает администратор
через кнопку бота. Статус `complete` появляется только после результатов нод
и подтверждения реплики msk1. Существовавшая до rollout ошибка повторной
доставки уведомления в недоступный Telegram-чат (`chat not found`) не связана
с этим изменением.

2 октября 2026 Core обновлён отдельно до `balagan-refresh-core:619c5a3-wss1`.
Образ собран поверх прежнего `ae8caef` с заменой только `workers.py` и
`api.py` через `release/Dockerfile.core-worker-hotfix`; версии зависимостей и
миграции не менялись. Прежний образ сохранён для отката. Регулярная сверка
реплики и синхронная обработка WSS-отчётов теперь не блокируют event loop.
После переключения 14 последовательных проверок статуса refresh-задания
вернули `200/complete` (максимум около 2,1 с); первый запрос пришёлся на
старт контейнера. Core и Billing `/health` возвращают `200`, четыре ноды
отображаются подключёнными. В логах остаются исключения при обрыве WSS
(`WebSocketDisconnected` и неудачная отправка команды в закрытый сокет);
фоновые повторы продолжаются. Эта отдельная проблема требует наблюдения.

## Family Bot (после отдельного разрешения на production)

В `docker-compose.yml` сервис `family_bot` вынесен в профиль `family` и
работает отдельным контейнером без опубликованных портов и доступа к БД.
Для запуска нужны непустые `BALAGAN_FAMILY_BOT_TOKEN`,
`BALAGAN_FAMILY_BOT_ADMIN_IDS` (список Telegram ID через запятую) и
`BALAGAN_FAMILY_API_KEY`. Последний передаётся Core как
`BALAGAN_CORE_FAMILY_API_KEY`, боту — как `BALAGAN_FAMILY_BOT_CORE_API_KEY`.
Ключ должен отличаться от общего Core admin key. Выполнить миграцию Core
0014 до запуска бота. Перед включением в production проверить создание
одного canary-родственника, отсутствие запрещённых заголовков на Core и
msk1, доступность CDN URI, а затем отзыв ссылки и VPN credentials.

Токен бота и семейный ключ хранятся только в секретах окружения, не в Git.
Включение: `docker compose --profile family up -d --build family_bot` после
обновления Core. На сервере Core с immutable snapshot вместо изменения
основного Compose использован описанный ниже overlay.

Для Core, запущенного из immutable snapshot без `.git`, предусмотрен overlay
`core/family-bot/ops/compose.family-production.yml`: два контекста сборки
указывают на изолированный release directory, а секреты находятся в отдельном
файле окружения с режимом `0600`. Overlay сохраняет рабочий production Compose
и даёт новым образам отдельные теги; предыдущий Core-образ остаётся доступен
для быстрого отката. Перед применением migration 0014 нужен проверенный
`pg_dump -Fc` базы `balagan`; прежние системные backup/healthcheck units
могут не соответствовать контейнерному deployment и не являются доказательством
наличия актуального бэкапа.

25 сентября 2026 family release `e740123` развёрнут на Core отдельным
контейнером `family_bot` и новым Core-образом с миграцией `0014`. Перед
миграцией создан и проверен custom-format backup Core; работающий production
Compose и прежние образы не перезаписывались. Canary-ссылка получила XHTTP CDN,
точные family-заголовки и одинаковое тело на Core/msk1, затем была отозвана:
оба endpoint ответили `410`, а команды нод были применены. Число обычных
активных подписок осталось прежним. Системный `balagan-core-backup.service`
уже до deployment был неисправен из-за попытки подключиться к host Unix socket
вместо контейнерного PostgreSQL; это отдельная операционная проблема.

Кнопочное меню family-бота развёрнуто отдельным образом
`balagan-family-bot:58e29a6`: Core и остальные контейнеры не пересоздавались.
При переключении использован дополнительный Compose overlay
`core/family-bot/ops/compose.bot-rollout.yml`, меняющий только image
`family_bot`. Предыдущий образ `balagan-family-bot:e740123` сохранён для
отката. После переключения polling запустился, Core `/health` вернул `200`.

Следующий образ `balagan-family-bot:aaa2168` добавляет нативную кнопку
копирования URL после создания и в списке действующих family-подписок.
Переключён только контейнер `family_bot` через тот же bot-only overlay;
предыдущий образ `58e29a6` сохранён для отката. После переключения Telegram
polling запустился без перезапусков, Core и Billing вернули `200`.

## Family: изоляция владельцев, карточки и очистка чата, 27 сентября 2026

Релиз `e278f7b` развёрнут на Core и Family Bot. Миграция `0015` назначила
всех 20 существующих family-записей (18 активных, 2 отозванные) согласованному
администратору. Проверено сохранение хэшей и зашифрованных токенов всех 83
существующих подписок. До миграции получены custom-format дампы обеих БД,
проверены через `pg_restore --list`, сохранены SHA-256 рядом с дампами.

Новый список открывается одним экраном с кнопками и пагинацией. Карточки
запрашиваются через owner-scoped API. Состояние очистки сообщений хранится
в volume `family_bot_state`; пользовательские сообщения удаляются после
обработки, предыдущий экран — после успешной отправки следующего.

Проверены все 20 ссылок на Core/msk1: тела и family-заголовки активных совпадают,
отозванные возвращают 410. Другие разрешённые администраторы видят пустой
собственный список и получают 404 при запросе чужой карточки. Ноды подключены
и синхронизированы. Контейнеры PostgreSQL, Billing и обычного Telegram Bot
не пересоздавались.

Исходный код релиза опубликован в `codex/family-owner-isolation`, commit
`268a8b0`; Git tree совпадает с локальным `e278f7b`. Production использует
новый release directory и существующие secret env files плюс `release.env`
с путём/тегом релиза. Повторное развёртывание берёт точные пути из Compose
labels контейнеров. Старые образы сохранены; rollback Core после 0015 нельзя
выполнять старой командой `alembic upgrade head`, не учитывающей новую ревизию.

## Непрерывная реплика подписок

Решение описано в [ADR 0020](adr/0020-subscription-edge-reconciliation.md).
При развёртывании сначала обновляют Node Agent на subscription edge,
проверяют `subscription-edge` на `127.0.0.1:2096`, включают
`node_agent_subscription_edge_enabled: true` и проверяют Nginx
`/subscription/{token}`. Следом обновляют Core и задают
`BALAGAN_CORE_SUBSCRIPTION_REPLICA_NODE_NAME` (имя зарегистрированной ноды).
Только после полной сверки body/headers для существующих подписок включают
`BALAGAN_CORE_SUBSCRIPTION_PUBLIC_URL` и меняют выдаваемые billing-ссылки.
Откат — вернуть клиентский URL на Core, не удаляя реплику. Порядок важен:
старый Node Agent отвергает новые `subscription.*` команды. Edge-контейнер
открывает общий SQLite-журнал только для чтения и не запускает миграцию;
миграцию выполняет пишущий Node Agent.

На продакшене уже может быть применена миграция Core 0012; её ревизия
сохранена в репозитории. Старые записи без `encrypted_token` не требуют
backfill: для передачи снимка используется имеющийся `token_hash`.

25 сентября 2026 решение развёрнуто на действующих Core и msk1 после
отдельного разрешения оператора. Клиентские URL уже указывали на msk1;
переключение URL при этом развёртывании не выполнялось. Перед следующими
обновлениями нужно сверять код и конфигурацию работающих контейнеров с веткой:
на серверах ранее были точечные изменения вне `main`, включая сбор статистики
Node Agent.

---

## Core Server

Core Server — единственный VPS с управляющей логикой.
Конкретный IP, провайдер и технические характеристики определяются
при развёртывании и не хранятся в документации репозитория.

Минимальные требования:
- CPU: 2 vCPU
- RAM: 2 GB
- Диск: 20 GB SSD
- ОС: Ubuntu 22.04 / 24.04 LTS

---

## Директория проекта на сервере

```
/opt/balagan/
├── BALAGAN-STUFF/  ← git clone репозитория
├── logs/
├── backups/
└── scripts/
```

---

## Первый запуск

```bash
# 1. Клонировать репозиторий
git clone git@github.com:Tim2la/BALAGAN-STUFF.git /opt/balagan/BALAGAN-STUFF
cd /opt/balagan/BALAGAN-STUFF

# 2. Создать .env из примера
cp .env.example .env
# Заполнить все переменные в .env

# 3. Запустить из рабочей копии BALAGAN-STUFF
docker compose --env-file .env up -d --build

# Миграции применяются backend-контейнером при старте

# 4. Проверить
docker compose --env-file .env ps
curl http://127.0.0.1:8000/health
curl http://127.0.0.1:2097/healthz
```

Для локальной разработки используется единственная рабочая копия проекта:
`BALAGAN-STUFF`. Старые compose-проекты должны быть остановлены перед запуском,
потому что Backend и Sub Hub занимают фиксированные порты `8000` и `2097`.

Production Core должен обновляться через `git pull` в рабочей копии
`/opt/balagan/BALAGAN-STUFF`. Ручное копирование кода или отдельные compose-файлы
не используются.

---

## Переменные окружения (.env)

```bash
# === CORE ===
APP_ENV=production
LOG_LEVEL=INFO

# === PostgreSQL ===
POSTGRES_DB=balagan
POSTGRES_USER=balagan
POSTGRES_PASSWORD=          # сгенерировать: openssl rand -base64 32 | tr -d '=+/' | cut -c1-32
POSTGRES_HOST=postgres
POSTGRES_PORT=5432
DATABASE_URL=postgresql+asyncpg://balagan:POSTGRES_PASSWORD@postgres:5432/balagan

# === Backend ===
BACKEND_SECRET_KEY=         # openssl rand -hex 32
BACKEND_HOST=0.0.0.0
BACKEND_PORT=8000

# === Telegram Bot ===
TELEGRAM_BOT_TOKEN=
ADMIN_IDS=                  # telegram_id через запятую

# === Robokassa ===
ROBOKASSA_MERCHANT_LOGIN=
ROBOKASSA_PASSWORD1=
ROBOKASSA_PASSWORD2=
ROBOKASSA_TEST_MODE=false

# === Sub Hub ===
SUB_HUB_HOST=0.0.0.0
SUB_HUB_PORT=2097
BACKEND_INTERNAL_URL=http://backend:8000

# === Provisioner ===
PROVISIONER_POLL_INTERVAL=5         # секунды
PROVISIONER_RECONCILE_INTERVAL=1800 # секунды (30 мин)
```

Credentials VPN-нод (panel login/password) добавляются в `.env` отдельно
при регистрации каждой ноды. Формат определяется в docs/vpn.md.

---

## Docker Compose сервисы

| Сервис | Образ | Порты | Зависимости |
|---|---|---|---|
| postgres | postgres:16-alpine | 127.0.0.1:5432 | — |
| backend | ./backend | 127.0.0.1:8000 | postgres healthy |
| provisioner | ./provisioner | — | backend healthy |
| telegram_bot | ./telegram_bot | — | backend healthy |
| sub_hub | ./sub_hub | 0.0.0.0:2097 | backend healthy |

PostgreSQL volume закреплён в compose как `balagan_postgres_data`.
Это production-safe настройка: повторный запуск compose из репозитория должен
использовать существующие данные, а не создавать новый volume.

---

## Обновление

### Миграция Core account/subscription

Переход на Core migration `0008` и Billing migration `billing_0010` выполняется
единым release gate. Перед остановкой сервисов обязательны отдельные custom-format
дампы `balagan` и `balagan_billing` с SHA-256 checksums.

Порядок rollout:

1. Собрать новые образы Core и Billing, пока старые контейнеры работают.
2. Остановить Billing, затем Core, чтобы покупка не попала между версиями схемы.
3. Выполнить обе миграции одноразовыми контейнерами.
4. Запустить `python -m billing.backfill_core_subscription_links`, передав DSN
   обеих баз только через environment. Скрипт не печатает токены и должен
   завершиться с `unmatched=0`.
5. Запустить Core и дождаться успешного healthcheck и WSS-подключения ноды.
6. Запустить `python -m billing.repair_redacted_subscriptions`: он повторяет
   идемпотентный Core create только для исторических redacted URL и не ротирует
   identity. Затем запустить Billing.
7. Сверить counts и checksums identity/token/assignment/config, отсутствие
   queued/retrying jobs и desired/applied revision ноды.

Rollback выполняется восстановлением обоих согласованных дампов; downgrade для
этих миграций намеренно запрещён, поскольку обратное разделение account identity
не должно выполняться частично.

```bash
cd /opt/balagan/BALAGAN-STUFF
git pull origin main
docker compose --env-file .env up -d --build
docker compose --env-file .env ps
```

---

## Порты

| Порт | Сервис | Доступ |
|---|---|---|
| 22 | SSH | Только авторизованные ключи |

## Добавление VPN-ноды

Штатный путь новой ноды находится в `nodes/ansible` и не требует ручного
создания x-ui inbound или локальных агентов.

1. Выдать чистый Ubuntu 24.04 server и проверить его SSH host key.
2. Направить основной домен ноды и, если нужен CDN-профиль, CDN-домен на новый
   IP. Настройка внешнего CDN edge выполняется в кабинете выбранного провайдера.
3. Создать приватные inventory и vars командой `generate-node-bundle`.
4. Передать Core admin key через скрытый environment prompt либо заранее
   выпущенный `BALAGAN_NODE_ENROLLMENT_TOKEN`.
5. Запустить `deploy-node clean`. Wrapper автоматически выбирает Python и
   Ansible из `.venv`, собирает и хеширует wheel, получает одноразовый enrollment
   token и последовательно выполняет playbooks `01`–`07`.
6. Не добавлять приватный bundle, Vault password, admin key или enrollment token
   в Git.

Пример подготовки приватного bundle:

```bash
nodes/ansible/bin/generate-node-bundle \
  --name nl-02 \
  --ip 192.0.2.10 \
  --domain neth2.example.test \
  --cdn-domain cdn-neth2.example.test \
  --acme-email operator@example.test \
  --output-dir /private/balagan/nl-02

BALAGAN_INVENTORY=/private/balagan/nl-02/hosts.ini \
BALAGAN_VARS_FILE=/private/balagan/nl-02/node.yml \
BALAGAN_CORE_ADMIN_KEY='read-from-secret-store' \
nodes/ansible/bin/deploy-node clean
```

Значения в примере обезличены. До запуска DNS основного и CDN-домена должен
указывать на новую машину, а SSH host key должен быть проверен оператором.

После шага 07 должны быть зелёными public TLS, пять пользовательских inbound
listener (`8443/tcp`, `9443/tcp`, `10443/tcp`, `5443/udp`, `6443/tcp`),
loopback agents, WSS Core connection и full snapshot существующих активных
пользователей. Ежедневный timer автоматически продлевает mTLS identity ноды.
| 80 | Nginx (HTTP → HTTPS) | Открыт |
| 443 | Nginx (HTTPS) | Открыт |
| 2097 | Sub Hub | Открыт (subscription links) |
| 5432 | PostgreSQL | 127.0.0.1 only |
| 8000 | Backend | 127.0.0.1 only (через Nginx) |

---

## Бэкапы

```bash
# Ручной бэкап PostgreSQL
/opt/balagan/scripts/backup.sh

# Автоматический (cron, каждую ночь в 03:00)
0 3 * * * /opt/balagan/scripts/backup.sh
```

Бэкапы сохраняются в `/opt/balagan/backups/` и не входят в Git.

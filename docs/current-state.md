# Текущее состояние BALAGAN

## Рабочее окружение на 24 декабря 2026

После PR №30 на Core развернули релиз `6937031`. Для пяти приложений сверили digest с манифестом. Все пять контейнеров запустились без повторных перезапусков. Core, Billing и публичный вход вернули HTTP 200. Все три ноды переподключились.

Состояние конкретного сервера определяют его контейнеры, миграции и закрытые настройки. Для повторной проверки
используйте [диагностику](operations.md). [Схема взаимодействия](architecture.md)
и [процедура выпуска](deployment.md) описывают устройство системы.

### Core после обновления в 19:22 UTC

| Процесс в Docker | Назначение | Ревизия релиза |
|---|---|---|
| `balagan-live-core` | API, управление нодами, фоновые задачи и подписки | `6937031` |
| `balagan-live-billing` | Коммерческие подписки, заказы и выдача | `6937031` |
| `balagan-live-telegram-bot` | Интерфейс покупателя и администратора | `6937031` |
| `balagan-live-family-bot` | Семейные подписки и управление ротацией | `6937031` |
| `balagan-live-node-rotation-worker` | Выполнение операций замены VPS | `6937031` |
| `balagan-live-edge` | Nginx, HTTPS, WSS и маршрут webhook | Сохранён прежний образ |
| `balagan-live-postgres` | Две БД с отдельными миграциями и ролями | Сохранён прежний образ |

На момент проверки работали все семь контейнеров.

### Проверка окружения до выпуска в 13:45 UTC

С хоста доступны Core на `127.0.0.1:8080`,
Billing на `127.0.0.1:18090` и PostgreSQL на `127.0.0.1:5433`. Оба HTTP
обработчика `/health` вернули 200. Nginx публикует HTTPS на порту 443.
Ревизии БД из `alembic_version` составляют `0019` для `balagan` и `billing_0015`
для `balagan_billing`. Перед релизом сверяйте их с миграциями нужного образа.

На хосте есть таймеры резервного копирования, финансовой выгрузки, мониторинга
и обслуживания сертификатов. Для `balagan-core-backup`, `balagan-finance` и
`balagan-ops-monitor` systemd показал `Result=success`. Свежесть копий на удалённом
хранилище и результат тестового восстановления требуют отдельной проверки.

### Ноды и подписки

| Нода | Назначение | Включённые профили со статусом `ready` |
|---|---|---|
| `neth1` | VPN, пул `production` | `xhttp-cdn`, `vless-tcp`, `xhttp-direct` |
| `uk1` | VPN | `xhttp-cdn`, `xhttp-cloudflare`, `websocket-cloudflare` |
| `msk1` | Выдача подписок, пул `subscription-edge` | 0 VPN-профилей |

Все три ноды имели состояние `active`, `connected=true` и свежий отчёт за
последние три минуты. На момент среза число задач выдачи старше пяти минут
по критерию мониторинга равно нулю. Статус входа отражает отчёт агента.
Доступность конкретной сети клиента проверяется отдельно. Состав подписки
зависит от тарифа и правил [публикации](subscription.md).

### Границы эксплуатационных данных

Для выпуска используйте [манифест GHCR](ci-cd.md) и [процедуру обновления](deployment.md).
Для диагностики используйте [инструкцию дежурного](operations.md). Для восстановления
БД используйте [проверку резервных копий](postgres-recovery.md).

---

## Журнал предыдущих развёртываний

Ниже сохранены результаты отдельных проверок и прежние схемы запуска. Указанные
там порты, профили, команды systemd и версии относятся к дате соответствующей записи.

## Платное продление — установлено на ядре, 29 октября 2026

Исправлена потеря выбранной подписки между кнопкой «Продлить» и платёжным
заказом: явный `subscription_id`, операция `renew`, сохранение URL и ключей.
Старые кнопки направляются к выбору подписки либо подтверждению новой покупки.
Миграции БД не нужны; ранее созданные подписки не объединяются автоматически.
После согласования обновлены только Billing и основной бот. Core, family-бот,
PostgreSQL и StuffNET не пересоздавались. Проверены health, polling, маршрут
webhook и отказ продления несуществующей подписки без создания платежа.
Реальная покупка владельцем после выкладки пока не проверена.
Контракт и ограничения: [платное продление](customer-paid-renewals.md).

## A04 — автоперезапуск PostgreSQL, 11 октября 2026

Фактическая политика PostgreSQL на ядре изменена с `no` на `unless-stopped`
без остановки/пересоздания БД. Настройка закреплена в действующем и Git-базовом
Compose; эффективные overrides проверены. PostgreSQL healthy, Core/Billing
`/health` 200, webhook GET 405. На одноразовом PostgreSQL 16 подтверждены
автоматический запуск после immediate shutdown и сохранность тестовой строки.
Добавлены три регрессионных теста и CI crash drill.
Дополнительно на изолированной тестовой связке Core/Billing/PostgreSQL прошли
длительная недоступность БД, автоматическое восстановление после её crash
и холодный запуск приложений раньше БД. Проверялись прикладные запросы к данным,
а не только liveness. Добавлен повторяемый CI application recovery drill.
После отдельного разрешения владельца выполнен реальный reboot резервного хоста:
тестовые Core/Billing/PostgreSQL восстановились автоматически, прикладные запросы
дают 200, синтетические записи сохранены. StuffNET app/caddy/db также запустились
автоматически, его БД healthy. Ручного запуска контейнеров после reboot не было.
Одноразовые ресурсы удалены. Критерий A04 закрыт; рабочее ядро не перезагружалось;
подробности и границы: [восстановление PostgreSQL](postgres-recovery.md).

## Консолидация Git — 11 октября 2026

В `main` объединены A02, A03 и рабочая финансовая выгрузка.
19 исторических веток сохранены архивными тегами; реестр и границы
восстановления: [Git и восстановление](git-and-recovery.md).
Зафиксированы проверенные по хешам варианты исходников 15 компонентов.
Серверный WebSocket hotfix UK перенесён в основной VPN Adapter.

Исторические миграции Core/Billing исправлены в Git: обе полные цепочки
и повторный `upgrade head` прошли на одноразовом PostgreSQL 16.
Итого пройдено 374 теста. Упоминания старых ошибок миграций ниже относятся
к предыдущему этапу A03. Полного развёртывания с нуля не было.
Эта консолидация не перезапускала приложения и не активировала новое ядро.

## A03 — раздельные роли PostgreSQL, 11 октября 2026

Core использует `balagan_core_runtime`, Billing — `balagan_billing_runtime`.
Владельцы соответствующих БД, public-схем и прикладных объектов — отдельные
`balagan_core_migrate`/`balagan_billing_migrate`. У четырёх ролей нет SUPERUSER,
CREATEDB, CREATEROLE, REPLICATION, BYPASSRLS и членства в других ролях.
Рабочие роли имеют DML/sequence usage, но не DDL, TEMP, TRUNCATE, запись истории
Alembic или CONNECT к соседней прикладной БД. Права `balagan_finance` сохранены.

Из startup убран `alembic upgrade head`; он выполнен отдельно миграционными
ролями как no-op: рабочие схемы уже на Core `0017` и Billing `billing_0015`.
Миграционные секреты — root-only `/etc/balagan/db-roles`, не в HTTP-контейнерах
и не в CA bind-mount. Образы сохранены: Core `balagan-a02-core:20261011`,
Billing `balagan-ops-billing:d0cf62b`; остальные настройки контейнеров неизменны.
БД, боты, ноды и VPN adapters не перезапускались; пересозданы только Core/Billing.

Настройки закреплены в рабочем `.env` и исходном Compose, дополнительный последний
override: `/opt/balagan/deployments/database-roles-20261011/compose.database-roles.yml`.
Полный список прежних overrides сохранён в Docker labels и закрытом ops-каталоге.
Исходные контейнеры `balagan-stuff-{core,billing}-1-before-a03-20261011` оставлены
остановленными для отката. Закрытые проверенные pg_dump архивы, снимки конфигурации
и отчёт прав — `/opt/balagan/ops/a03-20261011`; клиентские БД локально не выгружались.

Итоговый production smoke: Core/Billing health 200, публичный GET webhook 405,
ноль рестартов/Traceback/ошибок прав с момента запуска. Три WSS connected,
desired/applied совпадают, незавершённый outbox пуст. Административный schema dump
проходит, финансовые column grants точно совпадают с исходным снимком.

Проверки: 11 unit tests и PostgreSQL integration test на одноразовом стенде;
отдельно DML, новые default grants, запреты DDL/SET ROLE/межбазового доступа,
сохранение финансовых column grants и инициализация обоих приложений.
Полный прогон миграций с нуля выявил **исторические**, воспроизведённые и под
`postgres`, ошибки Core (`runtime_status`) и Billing (зависимость `orders`).
A03 не исправляет их: это отдельная задача. Проверка прав не означает готовность
установки с пустой БД. Реальные платежи для smoke-проверки не создавались.

Процедура будущих обновлений и отката: [разделение ролей](database-role-isolation.md),
[ADR 0027](adr/0027-database-role-isolation.md). Перед окном переезда подготовленные
standby artifacts нужно обновить также ролями/секретами/Compose A03; резервное
ядро не активировалось, DNS не менялся.

## A02 — защита от устаревших команд, 11 октября 2026

На Core и управляющих агентах NL, UK и MSK1 адресно развёрнут revision fencing
из ADR 0026. Более старый user-state не исполняется поверх нового состояния
того же пользователя/inbound; поздний результат не перезаписывает актуальные
assignments/configs. Независимые пользователи и inbound не блокируют друг друга.
Core image: `balagan-a02-core:20261011`; agent image:
`balagan-a02-node:20261011-v2`. Образы закреплены в существующих Compose overrides.
Патч наложен на реальные runtime-версии, без замены остальных модулей старой Git-копией.

Все три WSS-соединения восстановлены, desired/applied совпадают, незавершённый
outbox пуст. Core/Billing health: HTTP 200. Клиентские UUID сохранены, Xray,
VPN adapters, Billing и subscription edge не пересоздавались. Старые контейнеры
и закрытые SQLite backups сохранены для аварийного отката; восстановление старой
БД поверх нового журнала недопустимо без отдельного анализа новых записей.

Первый canary NL автоматически откатился из-за исторических строковых ID в
payload. Bootstrap исправлен: используется нормализованный ledger, строгая
валидация новых сообщений сохранена. После этого совместимость проверена на
закрытых копиях реальных журналов непосредственно на каждой ноде, затем
выполнен успешный rollout. Клиентская БД локально не выгружалась.

Проверки: 55 agent tests; новые Core regression tests — 3; regression на точных
runtime-модулях — 11 для каждого агента. Общий Core suite прошёл первоначально
83 tests/7 skips, но на повторных прогонах нестабилен один тест закрытия WSS
`test_node_initiated_stream_negotiates_and_persists_capabilities`.
Это отдельно воспроизведено на baseline без A02 (исходы pass/fail/pass);
все A02 regression проходят. Пропущенные PostgreSQL migration tests относятся
к отдельной family-owner migration и не подтверждались этим прогоном.

Размер исторического журнала MSK1 остаётся около 2.1 GiB: A02 не решает retention
и другие пункты аудита. Резервное ядро не активировано; перед окном переезда
нужно обновить migration artifacts с текущего production, включая новый Core image.

## MSK1 — выделенный сервер подписок, 10 октября 2026

MSK1 больше не обслуживает VPN: Xray и 6 VPN-агентов отключены, публично
остались 22/80/443 TCP. Роль Core transport endpoint — subscription_edge
(pool=subscription-edge), исключённая из VPN fanout, reconcile и readiness.
Существующие subscription URL и HTTPS-публикация сохранены; служебная WSS
identity и резервные копии MSK1 не удалены. Детали: ADR 0025 и ops-stabilization.
Текущий Core image edge-only-20261010 основан на production uk1-two-inbounds,
его настройки сохранены. Health Core/Billing/edge успешны, существующая
подписка HTTP 200, delivery-check ready, dry-run VPN targets только 2/7/9.
Мониторинг отправляет оповещения через @balagan_family_bot двум администраторам.
Предыдущие разделы ниже описывают исторические этапы и не отменяют эту конфигурацию.

## Стабилизация выдачи и эксплуатации, 6 октября 2026

Новая выдача и продление ожидают полной публикации subscription edge перед
уведомлением пользователя. Состояние ожидания сохраняется в billing provision job;
повторная проверка не создаёт новую подписку и не повторяет entitlement mutation.
Точечная публикация запускается через закрытый delivery-check API Core.
Подробности, backup scripts и monitoring описаны в `ops-stabilization.md` и ADR 0024.
Core/Billing rollout `d0cf62b` проверен в production: health=ok, delivery-check
ready=true для существующей подписки, полный restore обеих БД на backup node
успешен. Monitoring активен на Core; внешний Telegram monitoring ожидает
согласования доступа. Изменения находятся в ветке стабилизации.

## Независимые подписки с сентября 2026

Core хранит одну строку `users` на Telegram account и несколько независимых
`subscriptions`. Каждая подписка имеет собственные token hash, lifecycle,
тариф, срок, assignments, client configs и traffic counters. Billing связывает
строку через `core_subscription_id`. Миграция сохраняет прежние subscription ID,
token hashes, URL, сроки и node credentials, поэтому действующие подключения не
ротируются. Исторические Billing links сопоставляются с Core по SHA-256 токена.

Решение зафиксировано в ADR 0015 и заменяет промежуточный ADR 0014. Для rollout
требуются Core migration `0008` и Billing migration `billing_0010`.

Срез состояния: 11 сентября 2026 года. Это точка после успешного
canary-развёртывания, проверки клиентом Happ, включения production adapter
ЮKassa и rollout двух продуктовых уровней с телеметрией трафика. Документ описывает фактически
работающий новый runtime path; исторические `backend`, `sub_hub`,
`telegram_bot` и `provisioner` в него не входят.

## Что сейчас развёрнуто

| Контур | DNS | Компоненты | Состояние |
| --- | --- | --- | --- |
| Core | `core.balaganet.site` | Core, Billing ЮKassa, Telegram Bot, PostgreSQL, Nginx, timers | Работает |
| Node | `neth1.balaganet.site` | Xray, агенты, Nginx | Работает |

Секреты, IP-адреса, приватные inventory, клиентские URI и пути панели в Git не
записываются. Core application слушает `127.0.0.1:8080`, Billing —
`127.0.0.1:8090`, PostgreSQL — только loopback. Telegram Bot работает через
long polling и не открывает входящий порт.

В production развёрнут счётчик уникально приведённых пользователей на release
`20260830-referral-counter-5a5d1e9` и migration `billing_0006`. Проценты,
комиссии, баланс, выплаты и финансовый журнал удалены. Сохраняются реферальные
ссылки, промокоды и неизменяемая привязка пользователя к одному партнёру.

Сквозная телеметрия трафика для Happ использует цепочку `clientStats` 3x-ui →
локальные inbound-агенты → Node Agent → исходящий WSS → накопительные счётчики
Core → `subscription-userinfo`. Node Agent сопоставляет Xray UUID с числовым ID
подписки через durable journal, а Core суммирует значения всех inbound и нод.
Счётчики не сбрасываются при перезапуске агентов, а сброс исходного счётчика
Xray начинает новую накопительную дельту.

11 сентября устранён разрыв состояния после `suspend → upsert` и смены класса
доступа. Повторный upsert теперь включает уже существующего выключенного клиента.
Профильный `user.delete` использует native detach API 3x-ui и не удаляет общий
client из остальных inbound; generation tombstone создаётся только при полном
удалении пользователя. Production Core и Node синхронизированы на revision
`120/120`. Проверочный regions-пользователь имеет четыре активных связи, standard —
три без CDN; обе subscription URL отвечают `200`.

## Production Telegram/Billing контур

На Core независимо запущены `balagan-billing.service` и
`balagan-telegram-bot.service`. Billing использует отдельную базу
`balagan_billing`, service key для Bot API и production payment adapter
`yookassa`. Закрытые Billing API доступны лишь по loopback. Nginx публикует
только exact endpoint
`https://core.balaganet.site/billing/webhooks/yookassa` с rate limit; соседние
`/billing/*` наружу не маршрутизируются.

Telegram-интерфейс и покупка доступны всем пользователям. Bot создаёт durable
order и показывает внешний redirect checkout ЮKassa. Billing не доверяет телу
webhook: он повторно получает payment из API и сверяет provider ID,
`metadata.order_id`, сумму, валюту, `paid`, `status` и production-флаг. Потеря
webhook не требует ручной выдачи — pending orders сверяются фоном, а кнопка
«Проверить оплату» запускает ту же проверку немедленно. После успеха worker
вызывает идемпотентный Core API, а durable notification доставляет subscription
URL пользователю.

Базовый rollout ЮKassa выполнялся на Billing/Bot release `d6c7418`; текущий
affiliate release указан выше. Credentials ЮKassa проверены
read-only запросом API. Production smoke создал настоящий pending checkout на
200 ₽ без списания; checkout получен на домене ЮKassa. Контролируемый поддельный
`payment.succeeded` не изменил order: обратный GET вернул фактический `pending`,
payment event и provisioning job не появились. Неподтверждённый smoke payment
останется pending до автоматического истечения у провайдера.

Для HTTP Basic Auth ЮKassa требует один раз указать webhook URL в личном
кабинете; API-регистрация доступна только OAuth-интеграциям. До этой настройки
автоматическая выдача работает через polling, но webhook не ускоряет её.

Первый реальный платёж выявил ошибку renewal: Billing сохранял технический
маркер Core `<stable-token-redacted>` вместо уже известной subscription URL, и
выданная ссылка отвечала `404`. Срок entitlement и VPN UUID не пострадали.
Рабочая стабильная URL восстановлена из проверенного backup, её публичный ответ
повторно проверен (`200`, полный bundle). Billing больше не заменяет URL при
продлении и не создаёт notification с пустым или redacted token.

Повторная тестовая покупка добавляет длительность тарифа к фактическому сроку,
а несколько подтверждённых до завершения worker заказов резервируются
последовательно. Live-сценарий из первой покупки и трёх продлений прошёл без
ручного изменения дат: все orders стали `active`, Core и Billing сохранили один
итоговый срок, уведомления были доставлены. Core обновлён до migration `0003`;
Billing и Core разворачиваются совместно, чтобы entitlement API и worker не
расходились по версиям.

На Core сохранена автономная админ-панель
для трёх существующих администраторов. Панель позволяет смотреть статистику,
находить пользователя по Telegram ID или username, видеть и копировать его
подписку, выдавать тариф, приостанавливать доступ и просматривать журнал действий.
Все изменяющие операции проходят через
Billing API и записываются в `admin_actions`; Bot не обращается к PostgreSQL
напрямую. Billing обновлён до migration `billing_0005`.

Служебная выдача принимает числовой Telegram ID ещё не зарегистрированного
пользователя: Billing автоматически создаёт customer и запускает тот же durable
order/provisioning pipeline. Username можно использовать только для уже известного
customer из-за ограничений Telegram API. Повторный callback одного экрана
идемпотентен, а кнопка проверки показывает фактический order status. Ошибка
доставки одному Telegram chat не блокирует следующие notification.

Bot синхронизирует публичное приветствие со списком функций без внешних ссылок и
хранит одно актуальное сообщение каждого чата в отдельной SQLite-базе. При
переходах меняется
эта же карточка, а callback- и командные сообщения пользователя удаляются. После
развёртывания сервисы Core,
Billing и Telegram Bot остались активны; существующие customers и orders
сохранены. Перед переключением создан проверенный dump Billing и сохранены
предыдущие env, Nginx configuration и ссылки release в
`/opt/balagan/backups/yookassa-20260820T134934Z`. Реальное списание при smoke не
выполнялось.

25 августа совместно развёрнуты два уровня доступа. `standard` публикует три
обычных профиля ноды без XHTTP CDN, `regions` — полный набор из четырёх профилей.
Активные цены: 200/540/960 ₽ для `standard` и 300/810/1440 ₽ для `regions` за
1/3/6 месяцев. Трёхмесячный срок даёт скидку 10%, шестимесячный — 20%.
Прежние годовые планы выключены только для новых заказов: существующие
подписки, ссылки и история оплат не изменяются. Смена уровня для уже активной
подписки блокируется, чтобы не
смешивать оплаченные права; её нужно оформлять после завершения текущего срока.
Telegram Bot показывает один актуальный экран главного меню, выводит кнопку
копирования уже имеющейся подписки и использует те же продуктовые ограничения,
что Billing и Core. Экран оплаты сначала предлагает только два класса доступа;
после выбора класса отдельный экран показывает три срока с актуальными ценами
из Billing. Отдельный раздел «Мой VPN» удалён: вся информация находится на
главной карточке, а инструкция содержит копирование подписки и ссылки на Happ и
Anywhere.

21 сентября развёрнут commit `1ed5649` для Billing и Telegram Bot, применена
migration `billing_0014`. Production API предлагает сроки 1/3/6 месяцев с
ценами 200/540/960 ₽ для `standard` и 300/810/1440 ₽ для `regions`; годовые
планы сохранены в БД неактивными. Админ-панель получила явное продление
выбранной подписки без смены URL. До rollout создан custom-format dump Billing и
архив прежнего приложения в
`/opt/balagan/backups/20260921-six-month-plans-1ed5649`. Контрольные count/hash
52 существующих subscriptions до и после migration совпали, оба контейнера
имеют `restart=0`, Billing health, Telegram `getMe`, список тарифов и наличие
renewal route/button проверены без создания платежа или подписки.

Production release paths после rollout: Core
`/opt/balagan/core/releases/20260830-mtls-rotation-v2`, Billing
`/opt/balagan/billing/releases/20260825-admin-subscriptions-ad0439d`, Telegram Bot
`/opt/balagan/telegram-bot/releases/20260825-welcome-d76ffb4`. Core применил
migrations `0004` и `0005`, Billing — `billing_0004`. Перед переключением создан
проверенный PostgreSQL dump. Реальная активная подписка ответила `200`, выдала
четыре профиля, Happ routing и ненулевые upload/download; тестовый платёж при
rollout не создавался.

Core обновлён до release `3ebc676`: subscription endpoint добавляет стандартное
оформление Happ без Provider ID. Live-smoke существующей активной подписки
подтвердил `profile-title`, почасовое обновление, точный `expire`, Telegram-ссылки,
announcement и пользовательские названия `🇳🇱 Нидерланды-N` / `🇳🇱 Белые
списки`. Параметры подключения не перестраиваются — меняется только URI fragment
после `#`. Перед обновлением создан проверенный PostgreSQL dump, а wheel
предыдущего release сохранён для rollback.

Следующий Core release `75e3620` добавил subscription-level routing Happ без
Provider ID. Профиль `BALAGAN · РФ напрямую` автоматически активируется через
`happ://routing/onadd`: `category-bank-ru`, `category-gov-ru`, `vk` и private
сети идут direct, всё остальное остаётся за VPN благодаря `GlobalProxy=true`.
Весь `geoip:ru` и общая `category-ru` намеренно не включены.

## Публичные порты canary-ноды

| Порт | Назначение | Статус |
| ---: | --- | --- |
| `80/tcp` | HTTP redirect и ACME challenge | Включён |
| `443/tcp` | HTTPS-сайт и XHTTP CDN origin `/api-test` | CDN работает в Happ; direct VPN-профили этот порт не используют |
| `2053/tcp` | Публичная TLS-панель 3x-ui | Включена для оператора |
| `8443/tcp` | VLESS XHTTP direct + REALITY | Серверный E2E работает; текущая повторная проверка Happ не проходит |
| `9443/tcp` | VLESS gRPC + TLS, ALPN `h2` | Работает, проверен в Happ |
| `10443/tcp` | VLESS TCP + REALITY Vision | Серверный E2E работает; текущая повторная проверка Happ не проходит |

Внутренний HTTP 3x-ui слушает только `127.0.0.1:2054`. Локальные management API
vpn-agent используют `127.0.0.1:9101`–`:9104`; XHTTP CDN origin слушает только
`127.0.0.1:8003`. Публичный `cdn-neth1.balaganet.site:443` обслуживается CDN,
который приходит на основной origin hostname. Поэтому только `/api-test`
добавлен в основной HTTPS vhost; корень и остальные пути остаются сайтом.

## Как взаимодействуют компоненты

```mermaid
flowchart LR
  Operator["Оператор"] -->|"HTTPS API"| Core["FastAPI Core"]
  Client["Happ"] -->|"subscription URL"| Core
  Core --> DB[("PostgreSQL")]
  Node["Node Agent"] -->|"исходящий WSS + mTLS"| Core
  Node --> Journal[("SQLite journal")]
  Node -->|"127.0.0.1:9101"| XHTTP["vpn-agent xhttp-direct"]
  Node -->|"127.0.0.1:9102"| CDNAgent["vpn-agent xhttp-cdn"]
  Node -->|"127.0.0.1:9103"| GRPC["vpn-agent grpc"]
  Node -->|"127.0.0.1:9104"| TCP["vpn-agent vless-tcp"]
  Client -->|"cdn-neth1:443"| CDN["CDN edge"]
  CDN -->|"/api-test"| Nginx["Node Nginx"]
  Nginx -->|"127.0.0.1:8003"| XUI
  XHTTP --> XUI["3x-ui / Xray"]
  CDNAgent --> XUI
  GRPC --> XUI
  TCP --> XUI
```

1. Core хранит пользователей, desired state, assignments, очередь команд и
   готовые клиентские конфигурации.
2. Node Agent сам открывает единственное постоянное WSS-соединение к Core.
   Публичный management-порт на ноде для этого не нужен.
3. Команда сначала сохраняется в PostgreSQL outbox, затем доставляется Node
   Agent с семантикой at-least-once.
4. Node Agent дедуплицирует команду в локальном SQLite journal и вызывает все
   нужные inbound adapters по loopback HTTP.
5. Каждый vpn-agent управляет своим inbound через локальный API 3x-ui и
   возвращает Node Agent эффект и готовый URI. Node Agent отправляет результат
   Core, после чего URI появляется в стабильной subscription URL.
6. VPN-трафик Happ идёт напрямую на ноду и никогда не проходит через Core.
   Если Core недоступен, уже применённые подключения продолжают работать.

Главный Node Agent и локальные vpn-agent работают отдельными контейнерами одного
Docker Compose-проекта. Их объединяют descriptors в
`/etc/balagan/node-agent/inbounds.d`, общий локальный bearer token с
ограниченными правами и loopback API через host network. `x-ui` остаётся
systemd-сервисом. Core ничего не знает о XHTTP/gRPC внутренностях: он использует
generic adapter contract и capability report.

## Что подтверждено

- Нода зарегистрирована через одноразовый enrollment token и подключена к Core
  по WSS с mTLS.
- Четыре активных inbound имеют состояние `ready`; desired/applied revisions были
  синхронизированы.
- XHTTP CDN развёрнут как независимый inbound `127.0.0.1:8003` и adapter
  `127.0.0.1:9102`. Проверены точная URI, внешний CDN path, автоматическое
  создание/удаление синтетического клиента и полный data-plane до HTTP `204`.
  Core автоматически создал assignments и опубликовал CDN-конфигурации всем
  активным пользователям. Оператор импортировал реальную URI в Happ и подтвердил
  рабочее подключение.
- Выполнен lifecycle `create -> suspend -> enable -> delete`, включая сохранение
  прежнего UUID при восстановлении и `410 Gone` после удаления.
- Подтверждён повторный payment lifecycle: несколько оплаченных продлений
  суммируются, retry не сокращает срок. Последний live test payment продлил
  entitlement ровно на 30 дней, завершил единственный provision job, обновил
  четыре assignment и четыре опубликованных URI, а Bot доставил durable
  notification. Повторное создание order и подтверждение того же платежа
  идемпотентны и второй раз срок не изменяют.
- Production smoke автономной админ-панели подтвердил статистику и поиск
  пользователя, обязательную service-key авторизацию (`403` без ключа), отсутствие
  subscription URL в результатах поиска и пустой журнал до первого действия.
  Telegram API подтвердил точное публичное описание бота; durable UI-state база
  создана с закрытыми правами и начинает отслеживать чат после нового `/start`.
- После исправления выдачи production smoke release `5356ed0` подтвердил новые
  endpoints order status и admin actions, сохранность существующих customers,
  orders, notification и UI-state, а также отсутствие warning после startup.
  Изменяющие admin-операции на реальных пользователях при smoke не выполнялись.
- Production smoke Core release `3ebc676` подтвердил `200 OK` для существующей
  подписки, все стандартные Happ headers, четыре опубликованных URI с новыми
  названиями, повторное подключение Node Agent по WSS и зелёный штатный
  healthcheck. Фактическое отображение после refresh в приложении Happ остаётся
  отдельной клиентской проверкой.
- Production smoke Core release `75e3620` подтвердил корректный `routing` header,
  декодирование точного набора direct-категорий, сохранение четырёх опубликованных
  VPN-конфигураций, доступность GeoSite URL и зелёные healthchecks всех Core
  сервисов. Клиенту остаётся обновить подписку, переподключиться и подтвердить
  маршруты в актуальной версии Happ.
- Production routing profile расширен узким direct-набором `yandex`, `ozon`,
  `wildberries` и доменом `twinby.com`. Он не включает широкие
  `category-ru`/`geoip:ru`, поэтому остальные направления продолжают идти через
  VPN. Реальная subscription response содержит обновлённый routing header.
- 20 августа Xray закреплён независимо от 3x-ui на client-matched версии
  `26.6.27`. XHTTP direct переведён из `auto` в `packet-up`, а XHTTP direct/CDN
  получили POST до 1 МБ, HTTP/2 keepalive 15 секунд и ограниченное повторное
  использование соединений для более быстрого восстановления после смены сети.
  Все четыре опубликованных профиля прошли внешний Xray E2E с HTTP `204`;
  обязательной остаётся ручная проверка Wi-Fi/LTE handoff в актуальном Happ.
- 25 августа проверка нестабильности не выявила падений Core/Node/Xray, потерь
  между серверами, исчерпания conntrack, памяти или файловых дескрипторов.
  Для уменьшения зависания transport после смены IP XHTTP reuse сокращён до
  60–120 секунд и 120–240 запросов, а на всех inbound включены TCP keepalive
  30/15 секунд и `tcpUserTimeout=30000`. Core успешно переиздал конфиги 17/17
  активным пользователям; Node применил revision 82/82. Healthcheck получил
  десятисекундное retry-окно и прошёл тест при одновременном рестарте агента.
  Rollback хранится на ноде в
  `/root/balagan-backups/stability-20260825T1925Z`.
- После отказа `www.microsoft.com` из-за несовместимого REALITY handshake оба
  REALITY inbound переведены на `vkvideo.ru:443`. Цель подтверждена через
  `xray tls ping`, TLS 1.3, ALPN `h2`, изолированный REALITY probe и полный
  live-трафик XHTTP/TCP с HTTP `204`; опубликованные URI обновлены без смены UUID.
- Автоматический reconciler хранит серверную Reality-цель в актуальном поле
  `realitySettings.target`, поэтому `vkvideo.ru:443` виден в 3x-ui. Legacy-поле
  `dest` мигрировано без ротации private key, short ID, UUID или клиентов.
- Для XHTTP и gRPC опубликован uTLS fingerprint `firefox`. TCP-профиль
  использует `qq` и сохраняет `xtls-rprx-vision` на
  `10443/tcp`; XHTTP и gRPC не получают несовместимый для них `flow`, а
  `443/tcp` обслуживает сайт и отдельный CDN path. CDN и gRPC проверены в Happ;
  повторная клиентская проверка остаётся обязательной для XHTTP direct и TCP.
- 3x-ui хранит private key REALITY как рабочий server secret, а производный
  public key дополнительно публикуется в `realitySettings.settings.publicKey`
  вместе с share-метаданными. Это позволяет видеть public key в панели без
  изменения клиентского `pbk` или дублирования private key.
- Проверены автоматическое продление публичных сертификатов, локальный
  backup/restore PostgreSQL, health timers и rollback vpn-agent.
- Публичный `443` оставлен сайту и CDN origin path `/api-test`, публичная панель
  сохранена на `2053`, а встроенный subscription listener 3x-ui не используется.
- Сквозной live test `test payment -> Billing -> Core -> WSS -> Node Agent ->
  vpn-agent -> x-ui -> Subscription Hub -> Xray` завершён для всех четырёх
  опубликованных профилей. gRPC, XHTTP direct и VLESS TCP дали HTTP `204` с
  внешнего Core host; XHTTP CDN дал HTTP `204` через реальный CDN edge.
- После stability-rollout Core release `a1ea00a` bulk-refresh переиздал ссылки
  семи активным пользователям без смены UUID и subscription URL. Все 7 команд
  завершились `succeeded`; опубликованы 28 актуальных конфигов, по семь на
  каждый из четырёх профилей.
- После rollout 25 августа Node Agent продолжил отправлять traffic reports по
  исходящему mTLS WSS. Core накопил ненулевые счётчики и возвращает их в
  `subscription-userinfo`; все четыре management API vpn-agent отвечают `ok`.
  Во время preflight обнаружен истёкший node mTLS certificate. Сертификат
  перевыпущен тем же Core CA на тот же публичный ключ и node identity, после чего
  WSS восстановился без перерегистрации ноды или изменения VPN-конфигураций.
- 30 августа Core получил закрытый mTLS endpoint ротации identity, а на ноде
  установлен ежедневный systemd timer. Проверка выпустила новый сертификат на
  прежние private key и node identity со сроком до 29 сентября 2026 года,
  перезапустила только Node Agent и восстановила WSS. Нода осталась `active`,
  `connected` и синхронизированной на revision `84/84`; VPN UUID, inbound и
  пользовательские конфигурации не менялись. Штатное окно renewal — семь дней,
  срок выпуска Core — 30 дней.
- 9 сентября vpn-agent переведён на native share endpoint 3x-ui, используемый
  панелью для Copy URL и QR. После адресного refresh три URI тестового
  пользователя совпали с 3x-ui по всем connection parameters; Core изменил
  только читаемые fragment labels и выдал TCP+Reality первым. Отдельный Xray
  probe из этой subscription-ссылки получил HTTP `204` через VPN-ноду.
  PostgreSQL Core одновременно опубликован на хосте только через
  `127.0.0.1:5432`; данные в именованном volume и обе базы сохранены.
- 10 сентября TCP+REALITY тестовой ноды переведён с `ya.ru`/`firefox` на
  `m.vk.ru`/`qq` по образцу рабочего внешнего профиля. Ключи REALITY, UUID,
  short ID и `xtls-rprx-vision` сохранены. Core переиздал native-ссылку, а
  независимый Xray-клиент с Core получил HTTP `204` и выходной IP VPN-ноды.
- 10 сентября права Telegram-администратора перенесены из deployment env в
  `balagan_billing.customers.is_admin BOOLEAN NOT NULL DEFAULT FALSE`. Текущий
  оператор перенесён до переключения сервисов; Bot читает флаг перед каждым
  административным действием, а Billing повторно проверяет
  `X-Actor-Telegram-Id`. Migration `billing_0008`, проверки отказа и разрешения
  (`403/403/200`), кнопка admin из Bot-контейнера и оба runtime healthcheck
  подтверждены на Core.

Обезличенные fixtures из `contracts/fixtures` по-прежнему имеют отметку
`HAPP_IMPORT_NOT_VERIFIED`: проверка реального клиента относится только к URI,
которые выпустила canary-нода.

## Как проверить без изменения состояния

С рабочей станции:

```bash
curl --fail --silent --show-error https://core.balaganet.site/health
curl --fail --silent --show-error https://neth1.balaganet.site/
curl --silent --show-error https://cdn-neth1.balaganet.site/api-test
openssl s_client -connect neth1.balaganet.site:9443 \
  -servername neth1.balaganet.site -alpn h2 </dev/null
```

На Core:

```bash
systemctl is-active balagan-core nginx postgresql
systemctl is-active balagan-billing balagan-telegram-bot
systemctl status balagan-core-healthcheck.timer balagan-core-backup.timer
curl --fail http://127.0.0.1:8080/health
curl --fail http://127.0.0.1:8090/health
```

На canary node:

```bash
systemctl is-active x-ui docker
docker compose -f /opt/balagan/node/docker-compose.yml ps
systemctl status balagan-node-healthcheck.timer
curl --fail http://127.0.0.1:9101/health
curl --fail http://127.0.0.1:9102/health
curl --fail http://127.0.0.1:9103/health
curl --fail http://127.0.0.1:9104/health
```

Эти команды только читают состояние. Создание тестового пользователя меняет
production state и должно выполняться отдельным lifecycle-сценарием.

## Воспроизводимое развёртывание новой ноды

Нодовая часть сведена в `nodes/ansible`. Wrapper `bin/deploy-node` передаёт
исходники агентов и последовательно выполняет playbooks `01`–`07`:

1. подготовка Ubuntu;
2. сертификат и renewal;
3. Nginx и сайт на `443`;
4. pinned 3x-ui;
5. enrollment Node Agent внутри временного контейнера;
6. inbound и общий Compose с Node Agent и отдельными vpn-agent;
7. smoke test всей цепочки.

Для чистой машины используется `deploy-node clean`, для существующей legacy-ноды
— `deploy-node upgrade`. Production inventory, vars и Vault password хранятся
вне репозитория. Массовый rollout пока не выполнялся; обновления должны идти с
`serial: 1` и остановкой при первой ошибке.

## Финансовая выгрузка: установлена и проверена

На 10 октября 2026 отдельный `core/finance-exporter` установлен для почасового
чтения Billing и GET ЮKassa с публикацией в Google Sheets (ADR 0026,
`docs/finance-export.md`). После отдельного подтверждения созданы изолированное
окружение и SELECT-only роль; нативный шаблон сохранён с резервной копией.
Первая и повторная публикации проверены: 59 уникальных операций, 23 успешных
оплаты, неизвестных удержаний 0. Временный TLS-сбой Google OAuth выявлен при
rollout и покрыт ограниченными повторными попытками без отключения TLS.
Core/Billing/Bot остаются без изменений и не перезапускались.
Почасовой timer включён; тестовый алерт Family-бота доставлен двум получателям.

## Что намеренно отложено

- XHTTP CDN развёрнут и проверен серверным E2E и в Happ. Остались защита origin
  от прямого обхода CDN и фиксация provider policy.
- Root-каталог `telegram_bot` остаётся историческим и не используется новым
  runtime.
- Платежи: production adapter ЮKassa, публичный webhook route, polling и
  пользовательский checkout развёрнуты. Остались регистрация webhook URL в
  личном кабинете, одно контролируемое реальное списание/продление, фиксация
  применимой схемы чеков/54-ФЗ, оферты и процесса возврата.
- Разделение внутренних частей FastAPI Core на отдельные процессы не начато.
  Текущий Core — один application service; PostgreSQL, Nginx, backup и
  healthcheck уже независимы на уровне systemd.
- Offsite backup, внешний канал алертов, production secret store/rotation,
  observation window и расширение fleet.
- Наблюдение за стабильностью выбранного `vkvideo.ru` как REALITY target;
  автоматический preflight блокирует rollout при потере TLS 1.3/H2, а известный
  отказавший `www.microsoft.com` внесён в denylist.

Следующие VPN gates — защита origin от обхода CDN и повторная проверка XHTTP
direct/TCP в Happ. Product-разработка может параллельно продолжаться закрытием
production payment gates и наблюдением за первым реальным платежом. Текущий VPN
canary и Billing/Bot работают независимо.

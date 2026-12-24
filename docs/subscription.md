# Подписки BALAGAN

Ссылка идентифицирует одну подписку. Состояние доступа хранит Core, а готовый ответ может выдавать отдельная нода (edge). Успешная загрузка списка, готовность всех профилей и возможность подключиться проверяются отдельно. [Архитектура](architecture.md) · [ADR 0014](adr/0014-independent-purchased-subscriptions.md) · [ADR 0025](adr/0025-subscription-edge-only.md)

## Адрес и формат ответа

- При заданном `subscription_public_url` Core формирует ссылку с путём `/subscription/{raw_token}`. Иначе используется `public_url` и `/subscriptions/{raw_token}`. [Сборка ссылки](../core/control-plane/src/control_plane/api.py#L631)
- [Core](../core/control-plane/src/control_plane/api.py#L417) реализует оба варианта GET. [Локальный HTTP-сервис агента](../nodes/node-agent/src/node_agent/subscription_edge.py#L11) принимает только единственное число. Публикация маршрута через внешний прокси зависит от конфигурации окружения.
- Core ищет токен по хешу. Обычный административный ответ без исходного токена содержит заглушку. Для активной семейной подписки предусмотрено [восстановление ссылки владельцем](../core/control-plane/src/control_plane/api.py#L152). Для репликации достаточно `token_hash`, в том числе для старых записей без `encrypted_token`. [Миграция токенов](../core/control-plane/migrations/versions/0012_subscription_replica_token.py)

| HTTP | Core | Реплика |
|---|---|---|
| `200` | Токен найден, доступ к ссылке сохранён. Допускаются частичный список и пустое тело | Найден локальный снимок, включая пустой |
| `404` | Хеш неизвестен | Записи нет, путь или формат токена не подходит |
| `410` | Задан `revoked_at` либо подписка в состоянии `deleted` | Для хеша сохранена отметка удаления |

Успешный ответ — `text/plain; charset=utf-8`, по одному URI на строку, с завершающим переводом строки для непустого списка. Заголовок `Cache-Control: no-store` запрещает кеширование ответа. [Проверка токена](../core/control-plane/src/control_plane/services.py#L979) · [Формирование снимка](../core/control-plane/src/control_plane/subscription_replica.py#L83)

## Жизненный цикл

| Событие | Изменение в Core | Что видит клиент |
|---|---|---|
| Создание | `active`, стабильный токен и команды `user.upsert` | Профили появляются по мере публикации конфигураций |
| Истечение срока или приостановка | `suspended`, команда `user.disable`, удаление назначается через 30 дней с момента приостановки | Ссылка действует. Опубликованные URI могут оставаться в списке, отключение доступа зависит от исполнения команды |
| Возобновление | `enable_user` ставит `user.enable`. Продление через `set_entitlement` задаёт будущий срок и обновляет назначения с учётом тарифа | Ссылка сохраняется. Исключённые тарифом профили исчезают из выдачи |
| Наступил срок удаления | При очередной сверке `deleting` и `user.delete`. После удаления всех назначений текущего поколения Core завершает переход в `deleted`, отзывает токен и снимает конфигурации с публикации | В `deleting` обычная ссылка может ещё отвечать `200`. После отзыва Core возвращает `410` |
| Владелец отзывает семейную подписку | `revoke_family_subscription` отзывает токен уже при переходе в `deleting` | Core сразу возвращает `410`. На реплике изменение видно после применения удаления |

Фоновая проверка срока и обработка отложенного удаления выполняются на разных этапах. Продление в состояниях `deleting` и `deleted` отклоняется. [Переходы и продление](../core/control-plane/src/control_plane/services.py#L300) · [Фоновые задачи](../core/control-plane/src/control_plane/workers.py#L179) · [Завершение удаления](../core/control-plane/src/control_plane/services.py#L1374) · [Семейный отзыв](../core/control-plane/src/control_plane/services.py#L257)

## Отбор и оформление профилей Happ

Core расшифровывает опубликованные `client_configs` текущего поколения подписки. Вход должен быть включён. Ноды с `rotation_id` и пул `subscription-edge` исключаются. Тариф `standard` исключает `xhttp-cdn`, `regions` допускает этот профиль. Порядок задают `order_id` и имя входа, затем ID конфигурации, имя ноды и ID экземпляра. [Выборка](../core/control-plane/src/control_plane/services.py#L992) · [Фильтр тарифа](../core/control-plane/src/control_plane/services.py#L1361)

Core меняет только фрагмент URI после `#`. Явное имя входа имеет приоритет. Для остальных записей нумерация ведётся по нодам отдельно для обычных профилей и «Белых списков». Страна задаётся для ноды или берётся из общих настроек. Строку «Автоматический выбор» формирует клиент. [Подписи профилей](../core/control-plane/src/control_plane/subscription_presentation.py#L49)

| Заголовки | Содержание |
|---|---|
| `profile-title`, `profile-update-interval` | По умолчанию BALAGAN VPN и интервал в один час. Для `family` фиксированы VPN и один час |
| `X-Balagan-Subscription-Status` | Состояние подписки на момент формирования ответа |
| `subscription-userinfo` | Только при заданном `expires_at`. Содержит `upload` и `download` в байтах, `total=0` и `expire` в секундах Unix. Core учитывает разницы счётчиков из отчётов агента |
| `support-url`, `profile-web-page-url`, `announce` | Зависят от настроек. Для семейной подписки опущены, семейная метка в карточку не попадает |
| `routing` | При включённой маршрутизации передаёт профиль `happ://routing/onadd/…` для всей подписки, включая семейную |

[Заголовки](../core/control-plane/src/control_plane/subscription_presentation.py#L95) · [Счётчики](../core/control-plane/src/control_plane/services.py#L665) · [Настройки](../core/control-plane/src/control_plane/config.py#L20) · [Семейные подписки](adr/0021-family-subscriptions.md)

Профиль «BALAGAN · РФ напрямую» направляет напрямую категории банков и государственных сервисов, VK, Яндекс, Ozon, Wildberries, домен Twinby и сети из `PRIVATE_NETWORKS`. Остальной трафик по умолчанию направляется через выбранный профиль. Точные правила и источники GeoIP/Geosite задаёт [генератор маршрутизации](../core/control-plane/src/control_plane/subscription_presentation.py#L136). Импорт, активацию после загрузки геоданных и маршруты после переподключения проверяют отдельно в Happ на iOS и Android. Модульные тесты проверяют формат ответа.

## Репликация на ноду выдачи

1. [Фоновая сверка](../core/control-plane/src/control_plane/subscription_replica.py#L135) выбирает активную ноду по `subscription_replica_node_name` вне ротации. Адрес клиентской ссылки и имя целевой ноды настраиваются отдельно. По умолчанию сверка запускается каждые 60 секунд. При изменении только счётчиков трафика действует отдельный интервал, по умолчанию 900 секунд. [Параметры](../core/control-plane/src/control_plane/config.py#L20)
2. Core сравнивает канонический снимок с последней командой и доступным манифестом `subscription_replica_manifest` из [отчёта возможностей](../nodes/node-agent/src/node_agent/service.py#L404) или [heartbeat](../nodes/node-agent/src/node_agent/service.py#L489). Полный `digest` учитывает тело и прикладные заголовки. `structural_digest` игнорирует изменения счётчиков, сохраняя срок действия. [Расчёт хешей](../core/control-plane/src/control_plane/subscription_replica.py#L66)
3. При изменении снимка Core ставит `subscription.upsert` в транзакционную очередь. Свежий манифест после успешной команды позволяет обнаружить пропажу или расхождение снимка и повторить доставку. При отзыве или окончательном удалении Core при необходимости ставит `subscription.delete`. Обе команды идут через [тот же WSS](architecture.md#канал-управления-node-wss).
4. Агент проверяет содержимое и сохраняет ответ или отметку удаления в SQLite `subscription_replicas` по хешу токена. Версия записи равна `command_id`. Обновление допускается только при строго большей версии, поэтому запоздалый снимок не восстанавливает удалённую ссылку. [Применение](../nodes/node-agent/src/node_agent/journal.py#L420) · [HTTP-выдача](../nodes/node-agent/src/node_agent/subscription_edge.py#L11)

При разрыве WSS реплика обслуживает последний локальный снимок. Задержка отзыва может превысить интервал сверки. Исторический `subscription_cache` используется при [переносе старых данных](../nodes/node-agent/src/node_agent/journal.py#L100). Прежняя схема Sub Hub с `/sub/{token}` и выдачей Base64 описывает старый сервис. [ADR 0020](adr/0020-subscription-edge-reconciliation.md)

## Диагностика доставки

Административный `POST /api/v1/subscriptions/{user_id}/delivery-check` принимает ID подписки Core. Вызов может поставить команду сверки для этой подписки. Проверка исключает необязательные ноды из `subscription_optional_node_names`, ноды ротации и пул выдачи. [Маршрут](../core/control-plane/src/control_plane/api.py#L321) · [Условия готовности](../core/control-plane/src/control_plane/delivery.py#L17)

| `reason` | Что проверить |
|---|---|
| `configs_pending` | Должно быть хотя бы одно обязательное назначение текущего поколения с целью `active`. У всех таких назначений требуется `actual_status=active`. Проверить [команды и результаты](architecture.md#диагностика-по-этапам) |
| `edge_not_configured` | Проверить `subscription_replica_node_name`. Даже успешный прямой GET Core сам по себе не даёт готовность |
| `edge_pending` | Проверить активность целевой ноды, непустое тело, тип и статус последней команды, совпадение хеша токена и структуры ответа |
| `published` | `ready=true`. Последняя команда `subscription.upsert` завершилась как `succeeded` и соответствует текущему снимку без учёта изменения трафика. При жалобе на выдачу проверить доступность публичного маршрута и более свежий манифест |

Локальные `GET /health` и `GET /healthz` на реплике проверяют HTTP-обработчик. Если Core уже отдаёт `410`, а реплика ещё отвечает `200`, проверить время последнего отчёта, доставку `subscription.delete` и сохранение отметки удаления. В диагностике использовать только состояния, время и ID команд. Путь запроса содержит токен, тело ответа содержит данные подключения.

Проверки в репозитории — [представление Happ](../core/control-plane/tests/test_subscription_presentation.py), [доставка](../core/control-plane/tests/test_delivery.py), [сверка](../core/control-plane/tests/test_subscription_replica.py), [HTTP на ноде](../nodes/node-agent/tests/test_subscription_edge.py).

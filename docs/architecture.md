# Архитектура BALAGAN

Core управляет доступом, Node Agent применяет изменения на своей ноде. Клиент получает список конфигураций по HTTP и устанавливает VPN-соединение с выбранной точкой входа. VPN-трафик через Core не проходит.

## Компоненты и границы ответственности

| Компонент | Что хранит или делает | Реализация |
|---|---|---|
| Telegram-бот и Billing | Покупки, продления и связь покупки с подпиской Core. Billing обращается к административному HTTP API Core | [Состав сервисов](../docker-compose.yml), [клиент Core](../core/billing/src/billing/core_client.py) |
| Семейный бот | Обращается к отдельному API семейных подписок с проверкой владельца | [Маршруты](../core/control-plane/src/control_plane/api.py#L94), [проверка владельца](../core/control-plane/src/control_plane/services.py#L242) |
| Core control-plane | В PostgreSQL хранит учётные записи, подписки, токены, назначения, конфигурации и очередь команд | [Модели](../core/control-plane/src/control_plane/models.py), [миграции Core](../core/control-plane/migrations/versions/), [миграции Billing](../core/billing/migrations/versions/) |
| Node Agent | Открывает канал управления, ведёт журнал SQLite, вызывает локальные адаптеры входящих подключений (inbound) и возвращает результат | [Исполнение](../nodes/node-agent/src/node_agent/service.py#L182), [адаптеры](../nodes/node-agent/src/node_agent/adapters.py), [журнал](../nodes/node-agent/src/node_agent/journal.py) |
| Реплика подписок | Хранит готовые ответы Core и обслуживает HTTP локально. Пул `subscription-edge` исключён из выдачи VPN-профилей | [HTTP-обработчик](../nodes/node-agent/src/node_agent/subscription_edge.py#L11), [выборка Core](../core/control-plane/src/control_plane/services.py#L992) |

**Историческая схема.** Описание Backend → Provisioner → 3x-ui и отдельного Sub Hub относится к прежней реализации в `backend/`, `provisioner/` и `sub_hub/`. Переход зафиксирован в [ADR 0006](adr/0006-mvp-control-plane.md). [План MVP](mvp-baseline-and-codex-plan.md) описывает исходный проект. Для текущих состояний и форматов см. [модели Core](../core/control-plane/src/control_plane/models.py) и [контракт выдачи](subscription.md).

## От покупки до публикации

1. Billing создаёт подписку через `POST /api/v1/subscriptions` или меняет право доступа через `PUT /api/v1/subscriptions/{user_id}/entitlement`. В этих маршрутах `user_id` обозначает ID подписки Core. У одной учётной записи может быть несколько независимых подписок. [API](../core/control-plane/src/control_plane/api.py#L287) · [Переход к отдельным подпискам](../core/control-plane/migrations/versions/0008_user_accounts_and_subscriptions.py)
2. Core выбирает подходящие входы, записывает желаемое состояние назначений и в той же транзакции создаёт `commands` и `command_outbox`. Поколение подписки отделяет старые назначения, `desired_revision` задаёт порядок изменений на ноде. [Создание](../core/control-plane/src/control_plane/services.py#L81) · [Распределение](../core/control-plane/src/control_plane/services.py#L1149) · [Постановка команды](../core/control-plane/src/control_plane/services.py#L1296)
3. Диспетчер отправляет команды по открытой сессии ноды. Агент применяет их через локальные адаптеры. Core обрабатывает результат по назначениям, публикует полученные конфигурации и снимает предыдущие версии с публикации. [Диспетчер](../core/control-plane/src/control_plane/dispatcher.py) · [Обработка результата](../core/control-plane/src/control_plane/services.py#L819)
4. Core формирует [ответ подписки](subscription.md) из опубликованных записей. Отдельная команда переносит снимок на реплику. Billing проверяет готовность через [клиент проверки доставки](../core/billing/src/billing/core_client.py#L86).

## Канал управления Node WSS

После [регистрации ноды](../core/control-plane/src/control_plane/enrollment.py) агент инициирует исходящее соединение с `/control/v1/stream` по WSS с mTLS. Прокси должен передавать удостоверенную идентичность ноды в доверенном заголовке. Core проверяет активность ноды, соответствие `hello` и совместимость протокола. Реестр соединений хранится в памяти процесса Core. [Обработчик Core](../core/control-plane/src/control_plane/api.py#L517) · [Реестр](../core/control-plane/src/control_plane/gateway.py) · [Клиент агента](../nodes/node-agent/src/node_agent/control.py#L57)

- `capability_report` сообщает о доступных входах. `heartbeat` поддерживает сведения о присутствии, `traffic_report` передаёт счётчики. Для сверки желаемого состояния предусмотрен `GET /control/v1/nodes/{node_id}/desired-state` с проверкой идентичности ноды. [Отчёты и снимок](../core/control-plane/src/control_plane/api.py#L436) · [Формирование отчётов](../nodes/node-agent/src/node_agent/service.py#L404)
- `command_ack` подтверждает приём. Итог операции приходит в `command_result`. При согласованном `result_ack.v1` агент хранит результат до подтверждения Core и повторяет отправку после разрыва. Журнал отслеживает дубликаты и блокирует устаревшие изменения по целям. [Подтверждение Core](../core/control-plane/src/control_plane/api.py#L475) · [Повтор агента](../nodes/node-agent/src/node_agent/control.py#L70) · [Контроль ревизий](../nodes/node-agent/src/node_agent/journal.py#L231) · [ADR 0023](adr/0023-control-result-ack-and-queue-backpressure.md)
- Фоновый цикл раздельно проверяет присутствие, истечение доступа, расхождения назначений и реплику. По умолчанию интервал heartbeat составляет 20 секунд, порог offline — 90 секунд, интервал общей сверки — 6 часов. [Цикл](../core/control-plane/src/control_plane/workers.py#L161) · [Настройки](../core/control-plane/src/control_plane/config.py#L56) · [Сверка назначений](../core/control-plane/src/control_plane/services.py#L1069)

## Диагностика по этапам

| Симптом | Что проверить |
|---|---|
| Core отвечает на `GET /health`, но агент отключён | Проверить mTLS и доверенный заголовок, статус ноды и обмен `hello`. Код закрытия `1008` указывает на проблему идентичности или допуска, `1002` возможен при несовместимой версии. Сверить время последнего heartbeat с порогом offline. [Проверки WSS](../core/control-plane/src/control_plane/api.py#L517) |
| Нет команд для новой ноды | Проверить `capability_report`, готовность входов, пул, участие в ротации и доступность профиля для тарифа. [Обновление возможностей](../core/control-plane/src/control_plane/services.py#L547) · [Назначение на новый вход](../core/control-plane/src/control_plane/services.py#L1250) |
| Команда застряла | Сопоставить `commands` и `command_outbox` по ID команды. Для `pending` проверить `available_at` и соединение, для `delivered` — число попыток, срок команды и результат в журнале. Повтор доставки начинается через 30 секунд с увеличением до 300 секунд. [Выборка и повторы](../core/control-plane/src/control_plane/dispatcher.py#L44) |
| Результат получен, но профиль отсутствует | Сопоставить поколение и фактическое состояние назначения с `client_configs.published`, затем проверить фильтры выдачи и [готовность реплики](subscription.md#диагностика-доставки). [Применение эффектов](../core/control-plane/src/control_plane/services.py#L897) |

Для разбора достаточно внутренних ID команд, состояний, времени и числа попыток. Полезная нагрузка команд может содержать готовые конфигурации. В отчёты не включать тела команд, ссылки подписок и содержимое журнала.

Локальные сценарии проверки — [жизненный цикл Core](../core/control-plane/tests/test_lifecycle.py), [канал агента](../nodes/node-agent/tests/test_control.py) и [журнал](../nodes/node-agent/tests/test_journal.py).

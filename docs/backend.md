# HTTP API и WSS BALAGAN

Для интеграции выбирайте процесс по владельцу данных. Core управляет доступом.
Billing ведёт продажи. Перед изменением маршрута сверяйте [схемы Core](../core/control-plane/src/control_plane/schemas.py),
[обработчики Billing](../core/billing/src/billing/app.py) и [контракты агентов](../contracts/).
Внизу приведены все явно декорированные маршруты этих сервисов и локального VPN Agent.
Путь указан внутри приложения, внешний reverse proxy может изменить префикс.

## Доступ и границы доверия

| Вызов | Как проверяется доступ |
|---|---|
| Billing → Core, административные маршруты `/api/v1` | Заголовок `X-Admin-Key`. При создании подписки передавайте стабильный `Idempotency-Key` для повторов одной операции. |
| Family → Core, `/api/v1/family` | Отдельный `X-Family-Key` и `X-Family-Admin-Id`. Core проверяет владельца подписки. Ротация дополнительно проверяет список операторов и разрешённые имена нод. |
| Telegram Bot → Billing | `X-Service-Key` на API клиентов и служебных маршрутах. Для административных операций требуется `X-Actor-Telegram-Id` с правами администратора в Billing. |
| ЮKassa → Billing | На Core внешний путь `/billing/webhooks/yookassa` проксируется в `/webhooks/yookassa`. Подтверждение статуса выполняется через API провайдера. [Платежи](payments.md) |
| Node Agent → Core | Первичная регистрация по одноразовому токену. Для WSS, целевого состояния и смены сертификата прокси удостоверяет клиента по mTLS и передаёт доверенный `X-Balagan-Node-Id`. Совпадение ID проверяет Core. |
| Node Agent → VPN Agent | Локальный HTTP с `Authorization: Bearer <backend_token>` для операций адаптера. `GET /health` доступен без ключа. |
| Приложение клиента → сервер выдачи | Токен в пути даёт доступ к конфигурациям. Обрабатывайте полный URL как секрет. [Правила ответа и диагностика](subscription.md) |

В `/api/v1/subscriptions/{user_id}` параметр `user_id` — идентификатор конкретной подписки Core.
В ответе `account_id` указывает на аккаунт, а `subscription_id` и его устаревший псевдоним `user_id` указывают на подписку. У пользователя могут быть несколько
покупок. Для совместимости Core поддерживает маршруты `/api/v1/users/{user_id}`. В Billing используйте список `/api/v1/customers/{telegram_id}/subscriptions`, чтобы выбрать конкретную покупку.

## Проверка выдачи и обновления

1. Для конкретной подписки вызовите `POST /api/v1/subscriptions/{user_id}/delivery-check`.
   Проверяйте готовность реплики и опубликованных конфигураций. Сам по себе успешный
   ответ `/health` говорит только о работе HTTP.
2. Для массового обновления бот вызывает Billing, который передаёт в Core задание
   с областью `admins` или `all`. Core возвращает HTTP 202 и `job_id`.
3. Читайте `GET /api/v1/maintenance/refresh-jobs/{job_id}`. После `queued` и `running`
   возможны `waiting_nodes` и `waiting_replica`. Проверяйте счётчики обработанных
   подписок и подтверждений. Завершение обозначается `complete`, при `failed`
   проверьте `failure_reason`. [Диагностика очереди](operations.md)

### Временная регистрация кандидата ротации

`GET /control/v1/features` публикует только список возможностей control plane,
без токенов и пользовательских данных. Worker требует rotation_test_identity.v1
до аренды. `POST /control/v1/rotation/enroll` принимает EnrollmentRequest
с одноразовым token, привязанным к rotation_id; ответ EnrollmentResponse.
Несовпадение scope даёт 409. Обычный `/control/v1/enroll` такой token отклоняет.

## Справочник маршрутов

В таблицах указаны имена обработчиков для поиска по коду. Входные параметры,
типы тела запроса и коды доменных ошибок определены в исходном файле каждого раздела.
Тестовая оплата доступна только с включённым тестовым провайдером.

### Core

[Реализация](../core/control-plane/src/control_plane/api.py)

| Метод | Путь | Обработчик |
|---|---|---|
| GET | `/health` | `health` |
| POST | `/api/v1/nodes` | `create_node` |
| POST | `/api/v1/family/subscriptions` | `create_family_subscription` |
| GET | `/api/v1/family/subscriptions` | `list_family_subscriptions` |
| GET | `/api/v1/family/subscriptions/{subscription_id}` | `get_family_subscription` |
| POST | `/api/v1/family/subscriptions/{subscription_id}/revoke` | `revoke_family_subscription` |
| POST | `/api/v1/enrollment-tokens` | `create_enrollment_token` |
| POST | `/control/v1/enroll` | `enroll_node` |
| GET | `/control/v1/features` | `control_features` |
| POST | `/control/v1/rotation/enroll` | `enroll_rotation_node` |
| POST | `/control/v1/certificate/rotate` | `rotate_node_certificate` |
| POST | `/api/v1/users` | `create_user` |
| POST | `/api/v1/subscriptions` | `create_user` |
| GET | `/api/v1/users/by-telegram-id/{telegram_id}` | `get_user_by_telegram_id` |
| GET | `/api/v1/users/{user_id}` | `get_user` |
| GET | `/api/v1/subscriptions/{user_id}` | `get_user` |
| POST | `/api/v1/subscriptions/{user_id}/delivery-check` | `check_delivery` |
| POST | `/api/v1/users/{user_id}/suspend` | `suspend_user` |
| POST | `/api/v1/subscriptions/{user_id}/suspend` | `suspend_user` |
| POST | `/api/v1/users/{user_id}/enable` | `enable_user` |
| POST | `/api/v1/subscriptions/{user_id}/enable` | `enable_user` |
| POST | `/api/v1/users/{user_id}/refresh-configs` | `refresh_user_configs` |
| POST | `/api/v1/subscriptions/{user_id}/refresh-configs` | `refresh_user_configs` |
| POST | `/api/v1/maintenance/refresh-active-configs` | `refresh_active_user_configs` |
| POST | `/api/v1/maintenance/refresh-jobs` | `start_refresh_job` |
| GET | `/api/v1/maintenance/refresh-jobs/{job_id}` | `refresh_job_status` |
| PUT | `/api/v1/users/{user_id}/entitlement` | `set_entitlement` |
| PUT | `/api/v1/subscriptions/{user_id}/entitlement` | `set_entitlement` |
| GET | `/subscriptions/{raw_token}` | `subscription` |
| GET | `/subscription/{raw_token}` | `subscription` |
| GET | `/control/v1/nodes/{node_id}/desired-state` | `desired_state` |
| WEBSOCKET | `/control/v1/stream` | `control_stream` |

### Ротация через Family API

[Реализация](../core/control-plane/src/control_plane/node_rotation_api.py)

| Метод | Путь | Обработчик |
|---|---|---|
| GET | `/api/v1/family/node-rotations` | `current` |
| POST | `/api/v1/family/node-rotations/prepare` | `prepare` |
| GET | `/api/v1/family/node-rotations/{op_id}` | `get` |
| POST | `/api/v1/family/node-rotations/{op_id}/start` | `start` |
| POST | `/api/v1/family/node-rotations/{op_id}/approve` | `approve` |
| POST | `/api/v1/family/node-rotations/{op_id}/reject` | `reject` |
| POST | `/api/v1/family/node-rotations/{op_id}/cancel` | `cancel` |
| POST | `/api/v1/family/node-rotations/{op_id}/recover` | `recover` |
| POST | `/api/v1/family/node-rotations/{op_id}/retry` | `retry` |

### Billing

[Реализация](../core/billing/src/billing/app.py)

| Метод | Путь | Обработчик |
|---|---|---|
| GET | `/health` | `health` |
| POST | `/api/v1/customers` | `customer` |
| POST | `/api/v1/promos` | `apply_promo` |
| GET | `/api/v1/partners/{telegram_id}` | `partner_stats` |
| GET | `/api/v1/plans` | `plans` |
| POST | `/api/v1/orders` | `create_order` |
| GET | `/api/v1/customers/{telegram_id}` | `get_customer` |
| GET | `/api/v1/customers/{telegram_id}/subscriptions` | `customer_subscriptions` |
| GET | `/api/v1/orders/{order_id}` | `get_order` |
| POST | `/webhooks/yookassa` | `yookassa_webhook` |
| POST | `/internal/v1/admin/partners` | `admin_create_partner` |
| GET | `/internal/v1/admin/partners` | `admin_partners` |
| GET | `/internal/v1/admin/partners/{ref_code}` | `admin_partner` |
| POST | `/internal/v1/admin/partners/{ref_code}/active` | `admin_partner_active` |
| DELETE | `/internal/v1/admin/partners/{ref_code}` | `admin_delete_partner` |
| POST | `/internal/v1/admin/discount-promos` | `admin_create_discount_promo` |
| GET | `/internal/v1/admin/discount-promos` | `admin_discount_promos` |
| GET | `/internal/v1/admin/discount-promos/{promo_id}` | `admin_discount_promo` |
| PATCH | `/internal/v1/admin/discount-promos/{promo_id}` | `admin_update_discount_promo` |
| GET | `/internal/v1/notifications` | `notifications` |
| POST | `/internal/v1/notifications/ack` | `acknowledge` |
| POST | `/internal/v1/admin/grants` | `admin_grant` |
| POST | `/internal/v1/admin/renewals` | `admin_renew` |
| GET | `/internal/v1/admin/stats` | `admin_stats` |
| POST | `/internal/v1/admin/refresh-jobs` | `admin_refresh_job` |
| GET | `/internal/v1/admin/refresh-jobs/{job_id}` | `admin_refresh_job_status` |
| GET | `/internal/v1/admin/customers` | `admin_customer_search` |
| POST | `/internal/v1/admin/customers/{telegram_id}/suspend` | `admin_suspend` |
| POST | `/internal/v1/test-payments/{order_id}/confirm` | `confirm_internal_test_payment` |
| GET | `/test-pay/{order_id}` | `test_checkout` |
| POST | `/test-pay/{order_id}/confirm` | `confirm` |

### Локальный VPN Agent

[Реализация](../nodes/vpn-agent/src/vpn_agent/api.py)

| Метод | Путь | Обработчик |
|---|---|---|
| GET | `/health` | `health` |
| GET | `/info` | `info` |
| GET | `/traffic` | `traffic` |
| POST | `/users` | `create_user` |
| GET | `/users/{uuid}` | `get_user` |
| DELETE | `/users/{uuid}` | `delete_user` |
| POST | `/users/{uuid}/enable` | `enable_user` |
| POST | `/users/{uuid}/disable` | `disable_user` |
| GET | `/users/{uuid}/config` | `get_user_config` |

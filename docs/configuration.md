# Настройки сервисов

Настройки читаются в контексте своего процесса. Локальный Compose передаёт
часть полей явно, при развёртывании Ansible добавляет настройки из закрытых
файлов. Соберите конфигурацию для выбранного способа запуска и проверьте её
через [инструкцию развёртывания](deployment.md). Для диагностики окружения
выводите имена отсутствующих параметров. Полный вывод `docker inspect` или
`docker compose config` может содержать действующие ключи и строки подключения.

## Какие параметры должны совпасть

| Источник | Получатель | Назначение |
|---|---|---|
| `BALAGAN_CORE_ADMIN_API_KEY` | `BALAGAN_BILLING_CORE_ADMIN_KEY` | Вызовы административного API Core из Billing |
| `BALAGAN_BILLING_SERVICE_API_KEY` | `BALAGAN_BOT_BILLING_SERVICE_KEY` | Запросы основного бота к Billing |
| `BALAGAN_CORE_FAMILY_API_KEY` | `BALAGAN_FAMILY_BOT_CORE_API_KEY` | Запросы Family-бота к Core. В Compose проверьте подстановку `BALAGAN_FAMILY_API_KEY`. Ключ должен отличаться от административного ключа Core. |
| `BALAGAN_CORE_SUBSCRIPTION_REPLICA_NODE_NAME` | Зарегистрированное имя узла выдачи | Выбор узла, чьё подтверждение проверяет Core |
| `BALAGAN_CORE_SUBSCRIPTION_PUBLIC_URL` | Внешний HTTPS-маршрут выдачи | Базовый адрес клиентских ссылок. Проверьте DNS, TLS и выдачу на тестовой подписке. |

## Перед первым запуском

- **Core.** Настройте `BALAGAN_CORE_DATABASE_URL`, `BALAGAN_CORE_CLIENT_CONFIG_FERNET_KEY`,
  пути CA и закрытого ключа. Сохраните ключ шифрования для восстановления
  уже записанных конфигураций. [Параметры Core](../core/control-plane/src/control_plane/config.py)
- **Billing.** Задайте `BALAGAN_BILLING_DATABASE_URL` и `BALAGAN_BILLING_CORE_URL`.
  Провайдер `test` требует `BALAGAN_BILLING_APP_ENV=test` и ключ подписи.
  Для `yookassa` нужны `BALAGAN_BILLING_YOOKASSA_SHOP_ID` и
  `BALAGAN_BILLING_YOOKASSA_SECRET_KEY`. Для `robokassa` валидатор возвращает ошибку.
  [Проверка параметров](../core/billing/src/billing/config.py)
- **Боты.** Основному нужны `BALAGAN_BOT_TOKEN` и `BALAGAN_BOT_BILLING_URL`.
  Семейному нужны собственный `BALAGAN_FAMILY_BOT_TOKEN`, `BALAGAN_FAMILY_BOT_CORE_URL`
  и `BALAGAN_FAMILY_BOT_ADMIN_IDS`. Храните SQLite каждого бота в отдельном томе.
  Для ротации также задайте в Core `BALAGAN_CORE_NODE_ROTATION_ADMIN_IDS`
  и `BALAGAN_CORE_NODE_ROTATION_SOURCE_NAMES`. [Основной бот](../core/telegram-bot/src/balagan_bot/config.py) · [Семейный бот](../core/family-bot/src/family_bot/config.py)
- **Ноды.** В YAML агента сверьте `core_url`, `node_name`, `state_dir`,
  `descriptors_dir`. Для новой ноды используйте одноразовую регистрацию.
  Сверьте адреса локальных адаптеров с дескрипторами входов и проверьте разрешения
  на журнал и ключи. [Конфигурация агента](../nodes/node-agent/src/node_agent/config.py) · [VPN Agent](../nodes/vpn-agent/src/vpn_agent/config.py)
- **Инфраструктура.** У worker есть собственный закрытый manifest, учётные
  данные облака, SSH и DNS. [Инструкция ротации](node-rotation.md) описывает
  права и каталог состояния. [Финансовый экспорт](finance-export.md) использует
  отдельную роль БД и доступ к Google Sheets.

## Интервалы Core

Значения по умолчанию относятся к [Settings](../core/control-plane/src/control_plane/config.py).
Префикс переменных — `BALAGAN_CORE_`. Изменение окружения требует повторного
запуска соответствующего процесса, так как загрузчик настроек кешируется.

| Поле | Значение по умолчанию | Что регулирует |
|---|---:|---|
| `HEARTBEAT_INTERVAL_SECONDS` | 20 с | Интервал обмена heartbeat |
| `OFFLINE_AFTER_SECONDS` | 90 с | Порог потери связи в Core |
| `ENTITLEMENT_SCAN_INTERVAL_SECONDS` | 30 с | Проверка сроков доступа |
| `RECONCILE_INTERVAL_SECONDS` | 21 600 с | Периодическая сверка назначений |
| `SUBSCRIPTION_REPLICA_INTERVAL_SECONDS` | 60 с | Сверка реплики подписок |
| `SUBSCRIPTION_TRAFFIC_SYNC_INTERVAL_SECONDS` | 900 с | Синхронизация трафика подписок |
| `COMMAND_DEADLINE_SECONDS` | 3 600 с | Общий срок команды |
| `REPLICA_COMMAND_RETENTION_DAYS` | 7 дней | Возраст для выборочной очистки истории реплик |

Интервал загрузки подписки клиентом задаёт отдельный параметр
`SUBSCRIPTION_UPDATE_INTERVAL_HOURS`, по умолчанию один час.
Проверяйте также [формат ответа и обработку на клиенте](subscription.md).

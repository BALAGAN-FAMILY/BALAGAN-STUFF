# Выдача и эксплуатация: октябрь 2026

Выдача завершена только после успешного POST
`/api/v1/subscriptions/{id}/delivery-check`. До этого order остаётся provisioning,
job сохраняет `last_error=awaiting_replica`, Core ID и реальную URL. Проверка каждые
пять секунд не повторяет создание и изменение entitlement. Требуются активные
assignments текущего поколения и успешная публикация актуального полного bundle.
Биллинг не рассылает уведомление о готовности при частичной выдаче.

Исключение: `BALAGAN_CORE_SUBSCRIPTION_OPTIONAL_NODE_NAMES` — JSON-список
имён нод, которые не блокируют готовность выдачи (для временно недоступной uk1:
`["uk1"]`). Назначения и команды таких нод сохраняются; восстановившийся агент
применяет их штатно, после чего конфигурации добавляются в опубликованную подписку.
Хотя бы одно обязательное назначение должно существовать, все обязательные
назначения должны быть active, и актуальный bundle должен быть подтверждён edge.
По умолчанию список пуст: прежнее строгое ожидание всех нод сохраняется.

Production 6 октября, 12:26 UTC: Core `balagan-ops-core:optional-uk1`,
дополнительный override `/opt/balagan/deployments/ops-20261006/compose.optional-core.yml`
применяется последним и задаёт `["uk1"]`. Billing не пересоздавался. Health Core
успешен, три обязательные ноды подключены, uk1 остаётся disconnected. Ожидавший
order 109 завершён, subscription 94/Core 122 стала active в 12:26:24 UTC,
уведомление 324 отправлено в 12:26:26 UTC. Локально 77 tests passed,
7 migration tests skipped (требуют disposable PostgreSQL).

Ops scripts находятся в `core/control-plane/ops`:

- `backup-container.py`: обе БД, проверка pg_restore, передача SSH с SHA-256;
- `backup-receive.py`: restricted forced command `put <filename> <sha256>`;
- `ops-monitor.py`: checks, Telegram incident/recovery, повтор через шесть часов.

Runtime configuration хранится в `/etc/balagan-ops` (root 0700), JSON файлы и
private key имеют 0600 и не попадают в Git. Core backup config: `directory`,
`container`, `destination`, `key`, `known_hosts`, `local_keep=3`. Backup receiver
пишет только в `/var/backups/balagan-core` под отдельным `balagan-backup` account.
SSH authorized_keys использует `restrict,command="/usr/bin/python3
/usr/local/lib/balagan-ops/backup-receive.py"`; script/root-owned directory должны
быть доступны account на чтение/исполнение. Retention на приёмнике — 30 суток.

Core monitor config: `role=core`, `postgres`, `backup_directory`, `token`,
`recipients`. Edge monitor дополнительно использует `role=edge`, `health_url`.
Токен на втором сервере требует явного согласования; Core-only monitoring
не может сообщить о полном отключении своего хоста.

Service `balagan-core-backup.service` запускает container script от root;
timer — ежедневно в 03:00 по времени сервера с random delay до пяти минут.
`balagan-ops-monitor.timer` запускает проверку каждые две минуты. Проверяются:
ошибка backup service, свежесть копий обеих БД (30 часов), диск (85%), выдача
старше пяти минут и heartbeat активных нод старше трёх минут.

Для rehearsal восстановить dump в отдельную временную БД PostgreSQL и сравнить
число основных записей. Не восстанавливать поверх production. Архивная проверка
`pg_restore -l` и SHA-256 передачи сами по себе не доказывают полный restore.

Старые Ansible backup templates описывают прежнюю конфигурацию. До их применения
следует сохранить текущие ops unit/config и перенести эти настройки в inventory;
старые playbooks не должны перезаписывать действующий off-host backup.

Production verification 6 октября: обе копии приняты с проверкой SHA-256,
восстановлены в изолированном PostgreSQL на backup node (115 Core subscriptions,
93 Billing subscriptions); временный контейнер после проверки удалён.
Core и Billing image `d0cf62b` прошли health, Core delivery-check для существующей
подписки вернул ready=true. Monitoring работает на Core, test message доставлен
двум согласованным администраторам. Edge monitoring с Telegram не включён:
перенос bot token заблокирован автоматической проверкой до явного согласования.

Release override `release/compose.ops-stabilization.yml` применяется последним
после действующих Core command/network overrides. Перед пересозданием Billing
обязательны production ЮKassa credentials, а не только PROVIDER=yookassa.
На первом переключении эти настройки были пропущены, что вызвало перезапуски;
исправленный override задаёт обязательные переменные, финальный Billing health=ok,
restart_count=0. Исходные образы сохранены для отката. Перед следующими rollout
следует проверять полный эффективный compose config без вывода секретных значений.

## Ограничение логов: 9 октября 2026

На Core диск был занят на 91% (свободно 1,8 GiB). Основной потребитель:
Docker JSON log Telegram-бота 3,5 GB, системный syslog 1,5 GB.
RAM не исчерпана (available около 880 MiB); кэш памяти не очищался.
Docker json-file не имел лимитов, пакет logrotate и его timer отсутствовали.

С согласия оператора сохранены последние 50 MiB лога бота и 20 MiB syslog
в root-only `/opt/balagan/deployments/log-cleanup-20261009/evidence-*`.
Накопленный syslog очищен, прежний bot container заменён с сохранением образа,
переменных окружения и named volume bot_state. Старый полный лог не сохранён.
Очищен apt cache; БД, backup dumps, журналы авторизации и VPN-ноды не изменялись.
Свободное место после очистки 6,6 GiB, занято 64%.

Пакет logrotate установлен; конфигурация rsyslog: daily, maxsize 20M,
rotate 7, compress, delaycompress. Отдельный `balagan-logrotate.timer`
проверяет размер каждый час и запускает logrotate с Nice=10;
штатный ежедневный logrotate.timer отключён во избежание дубля.
Размер ограничивается на момент проверки, не является жёсткой квотой.

Bot logging: json-file, max-size=20m, max-file=3, фактически применён после
пересоздания. Core/Billing/Postgres не перезапускались, их существующие
контейнеры пока сохраняют прежние logging options. Для следующего staged rollout
добавлять **последним**, после всех действующих image/environment overrides,
`release/compose.logging.yml` (на production:
`/opt/balagan/deployments/log-cleanup-20261009/compose.logging.yml`).
Не запускать только с исходными compose файлами: это может откатить образы,
настройки uk1 и credentials overrides. Compose logging limits применяются
только при пересоздании контейнеров. Отдельный family_bot в этот override не входит.

## Канал мониторинга: 10 октября 2026

По запросу оператора Core monitoring переведён в `@balagan_family_bot`.
Получатели сохранены: 7124288048 и 1040066763. Перед переключением проверена
идентичность бота через getMe и успешная доставка тестового sendMessage обоим.
Токен взят из environment уже работающего family_bot локально на Core и записан
атомарно в `/etc/balagan-ops/monitor.json` с правами 0600. Секрет не переносился
на другие серверы и не включён в репозиторий. Прежняя конфигурация и state
сохранены в root-only `/opt/balagan/backups/monitor-family-<UTC timestamp>/`.

State сброшен для однократного повторения актуальных инцидентов новым ботом;
дальше действует обычное подавление повторов на шесть часов и уведомления
о восстановлении. Timer активен, проверочный запуск service завершился success/0,
Core и Billing health=ok. Семейный бот и его выдача не менялись/не перезапускались.
Локальный legacy healthcheck не отправляет Telegram-сообщений. Сырые серверные
логи остаются на диске с ротацией, а не пересылаются в Telegram; перенесён канал
операционных уведомлений. Независимый мониторинг MSK1 по-прежнему не включён.

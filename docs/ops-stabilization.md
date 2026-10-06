# Выдача и эксплуатация: октябрь 2026

Выдача завершена только после успешного POST
`/api/v1/subscriptions/{id}/delivery-check`. До этого order остаётся provisioning,
job сохраняет `last_error=awaiting_replica`, Core ID и реальную URL. Проверка каждые
пять секунд не повторяет создание и изменение entitlement. Требуются активные
assignments текущего поколения и успешная публикация актуального полного bundle.
Биллинг не рассылает уведомление о готовности при частичной выдаче.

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

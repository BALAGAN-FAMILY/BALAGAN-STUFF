# Production gates после canary-развёртывания этапа 4

Документ фиксирует состояние временного IP-only canary на 18 августа 2026 года.
Адреса серверов, учётные данные, ключи и токены в репозитории не хранятся.

## Что проверено на реальной инфраструктуре

- Core и PostgreSQL 16 развёрнуты на отдельном Core host. FastAPI слушает только
  loopback, внешний HTTPS обслуживает Nginx.
- Node Agent зарегистрирован одноразовым enrollment token, установил исходящее
  WSS-соединение с клиентским сертификатом и передал capability report.
- На canary node установлен 3x-ui `v3.6.0` из pinned AMD64 artifact с SHA-256
  `3c6b72f216ca6acc6c0b99b1f90b629579a483824b6cf744b23aeba28ebf3bd3`.
  Удалённый `master/install.sh` не выполнялся.
- Проверены Bearer-аутентификация и global client API 3x-ui `v3.6.0`. Legacy
  adapter использует совместимый fallback для create/update/delete клиента.
- XHTTP direct + REALITY inbound проходит встроенную проверку конфигурации Xray
  и слушает публичный data-plane порт `443/tcp`.
- 3x-ui panel и vpn-agent слушают только loopback. Встроенный subscription
  server 3x-ui отключён; подписками владеет Core.
- Выполнен полный lifecycle через реальный control path: create -> subscription
  -> suspend -> enable с тем же UUID/config -> delete -> `410 Gone`.
- После проверки удалены synthetic client и активные assignments. Node остаётся
  подключённой, inbound имеет состояние `ready`.
- На Core включён ежедневный PostgreSQL custom-format backup с SHA-256,
  14-дневным retention и проверкой `pg_restore --list`. Первый архив успешно
  восстановлен во временную отдельную БД, схема и Alembic revision проверены.
- На реальной canary node выполнена преднамеренная rollback rehearsal: после
  неуспешного candidate health check Ansible восстановил pinned
  last-known-good vpn-agent, проверил service и HTTP health и остановил rollout.
- На Core и canary node включены пятиминутные systemd health timers. Они
  проверяют процессы, loopback API, PostgreSQL/backup freshness, Xray config и
  отсутствие неожиданного subscription listener 3x-ui. Первые запуски успешны.

## Блокирующие проверки перед production

- `HAPP_IMPORT_NOT_VERIFIED`: импорт synthetic XHTTP direct, XHTTP CDN и gRPC
  URI в реальный Happ не проверен. До этой проверки нельзя объявлять формат
  client config production-ready.
- XHTTP CDN и gRPC не развёрнуты: для них нужны утверждённые DNS-имена, публичные
  сертификаты и параметры CDN/reverse proxy.
- Временный Core ingress использует private CA и TLS-сертификат с IP SAN. Перед
  production нужны DNS и публичный TLS, при сохранении mTLS для node control.
- Секреты пока находятся в root/group-protected файлах на серверах. Перед
  расширением fleet нужен Ansible Vault либо внешний secret store и регламент
  ротации.
- Локальный backup/restore и health timers проверены, но до production нужны
  offsite-копирование, внешний канал доставки timer failure alerts и регламент
  периодической restore-репетиции.
  Replica/PITR остаются запланированным post-MVP улучшением согласно baseline.
- REALITY target для canary выбран только для технической проверки. Xray
  предупреждает о риске блокировки выбранной цели; production target требуется
  подобрать и проверить отдельно.
- Нужны observation window и только затем последовательное расширение fleet
  (`serial: 1`, `max_fail_percentage: 0`). Реальный rollback playbook уже
  проверен на canary.

## Следующая разрешённая последовательность

1. Выделить DNS-имена Core, XHTTP direct, XHTTP CDN и gRPC.
2. Настроить публичный TLS и CDN/reverse proxy, не меняя mTLS node-control path.
3. Развернуть CDN и gRPC как отдельные inbound instances и отдельные loopback
   vpn-agent processes.
4. Проверить три URI импортом в Happ и снять `HAPP_IMPORT_NOT_VERIFIED`.
5. Добавить offsite backup, внешний alert channel, secret rotation и
   observation window.
6. После observation window расширять fleet по одной ноде.

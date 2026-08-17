# Production gates после canary-развёртывания этапа 4

Документ фиксирует состояние canary на 18 августа 2026 года.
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
- gRPC + TLS inbound слушает отдельный публичный `9443/tcp`. TLS-проверка
  подтверждает SAN ноды, доверенную цепочку Let's Encrypt и ALPN `h2`.
- Core и node доступны по выделенным DNS-именам. Публичные сертификаты выпущены
  Certbot и автоматически продлеваются через systemd timer; node-control mTLS
  сохранён поверх публичного Core TLS.
- 3x-ui panel и vpn-agent слушают только loopback. Встроенный subscription
  server 3x-ui отключён; подписками владеет Core.
- Выполнен полный lifecycle через реальный control path и fanout на XHTTP direct
  и gRPC: create -> subscription -> suspend -> enable с тем же UUID/config ->
  delete -> `410 Gone`.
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
- XHTTP CDN отложен решением оператора. Перед его включением всё ещё нужны
  параметры CDN/reverse proxy и отдельная проверка origin-защиты.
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

1. Проверить XHTTP direct и gRPC URI импортом в Happ; после возврата к CDN
   проверить и третий URI, затем снять `HAPP_IMPORT_NOT_VERIFIED`.
2. Добавить offsite backup, внешний alert channel, secret rotation и
   observation window.
3. После observation window расширять fleet по одной ноде.

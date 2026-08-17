# Canary deployment report

Дата проверки: 18 августа 2026 года.

## Развёрнутые компоненты

| Host role | Компоненты | Сетевой контур |
|---|---|---|
| Core | Nginx, BALAGAN Core, PostgreSQL 16 | `80/443` public; application и DB loopback-only |
| VPN canary | Node Agent, vpn-agent, 3x-ui `v3.6.0`, Xray `26.7.28` | `443` data plane; management API loopback-only |

Core ingress временно использует private CA и IP SAN. Node control endpoints
защищены mTLS; внешний `X-Balagan-Node-Id` удаляется на границе Nginx, а identity
берётся из проверенного клиентского сертификата.

## Проверенные свойства

- Node Agent переживает штатный systemd restart и восстанавливает WSS session.
- Capability discovery восстанавливает inbound из degraded в ready без изменения
  descriptor-файла.
- Команды доставляются at-least-once и исполняются через локальный generic
  `legacy_vpn_agent_v0` adapter.
- Реальный 3x-ui `v3.6.0` поддержан через global clients API; клиент после
  lifecycle-теста удалён.
- При suspend готовая конфигурация не меняется, при enable используется прежний
  UUID, после delete subscription endpoint отвечает `410 Gone`.
- VPN data plane не проходит через Core. На VPN host нет публичного management
  listener или встроенного subscription listener 3x-ui.
- Systemd timer создаёт ежедневный PostgreSQL dump, проверяет архив и checksum.
  Первый dump успешно восстановлен в изолированную временную БД и удалён после
  проверки.
- Реальный Ansible rollback path проверен на vpn-agent: candidate health failure
  вызвал `rescue`, восстановление pinned LKG artifact, повторный restart и
  успешный HTTP health check. Serial rollout после отката был остановлен.
- На обоих host включены пятиминутные локальные health timers; первые ручные
  запуски и systemd unit verification завершились успешно.

## Артефакты canary

| Артефакт | SHA-256 |
|---|---|
| 3x-ui `v3.6.0` AMD64 release | `3c6b72f216ca6acc6c0b99b1f90b629579a483824b6cf744b23aeba28ebf3bd3` |
| Node Agent wheel | `85e2a7b32d27a52332cf37e6930f9973f180b728e777473a8cf7874cd0f46019` |
| vpn-agent wheel | `65b9d129564af2a2bd1f42ece87fb5291b3243957400c90c1a15dd92a14739a6` |

Фактические server-side конфиги, приватные ключи и credentials не являются
release artifacts и не копируются в Git.

## Незакрытый объём

Canary подтверждает только XHTTP direct и control plane. XHTTP CDN, gRPC,
публичный DNS/TLS, импорт в Happ, offsite backup/monitoring и production secret
management остаются обязательными gates в `production-gates.md`.

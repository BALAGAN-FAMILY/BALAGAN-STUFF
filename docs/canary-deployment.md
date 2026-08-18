# Canary deployment report

Дата проверки: 18 августа 2026 года.

## Развёрнутые компоненты

| Host role | Компоненты | Сетевой контур |
|---|---|---|
| Core | Nginx, BALAGAN Core, PostgreSQL 16 | `core.balaganet.site:80/443`; application и DB loopback-only |
| VPN canary | Node Agent, три vpn-agent, 3x-ui `v3.6.0`, Xray `26.7.28`, Nginx | `neth1.balaganet.site:443` сайт; `:2053` панель; `:8443` XHTTP direct; `:9443` gRPC; `:10443` VLESS TCP; local management API loopback-only |

Публичный Core ingress использует сертификат Let's Encrypt. Node control
endpoints дополнительно защищены mTLS: внешний `X-Balagan-Node-Id` удаляется на
границе Nginx, а identity берётся из проверенного клиентского сертификата.
Сертификаты Core и VPN node автоматически продлеваются через `certbot.timer`;
deploy hooks перезагружают только соответствующий сервис.

## Проверенные свойства

- Node Agent переживает штатный systemd restart и восстанавливает WSS session.
- Capability discovery восстанавливает inbound из degraded в ready без изменения
  descriptor-файла.
- Команды доставляются at-least-once и исполняются через локальный generic
  `legacy_vpn_agent_v0` adapter.
- Node Agent использует публичную DNS/TLS-точку
  `https://core.balaganet.site`, сохраняя private CA в trust store для mTLS.
- Реальный 3x-ui `v3.6.0` поддержан через global clients API; клиент после
  lifecycle-теста удалён.
- gRPC использует отдельный VLESS+TLS inbound на `9443/tcp`; сертификат проверен
  по имени `neth1.balaganet.site`, согласован ALPN `h2`.
- VLESS TCP + REALITY Vision использует отдельный inbound на `10443/tcp`.
- Публичный `443/tcp` принадлежит сайту-заглушке. Панель 3x-ui опубликована
  Nginx на `2053/tcp`, внутренний x-ui перенесён на `127.0.0.1:2054`.
- При suspend готовая конфигурация не меняется, при enable используется прежний
  UUID, после delete subscription endpoint отвечает `410 Gone`.
- Выполненный до переноса портов lifecycle подтвердил fanout на два inbound:
  тогда XHTTP direct использовал `:443`, gRPC — `:9443`. После того теста оба
  synthetic client были удалены; актуальный XHTTP endpoint теперь `:8443`.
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
- Новый реальный клиент импортировал в Happ все три активные конфигурации и
  подтвердил рабочее подключение. CDN в эту проверку не входит и остаётся
  отключённым.

## Артефакты canary

| Артефакт | SHA-256 |
|---|---|
| 3x-ui `v3.6.0` AMD64 release | `3c6b72f216ca6acc6c0b99b1f90b629579a483824b6cf744b23aeba28ebf3bd3` |
| Node Agent wheel | `165419955649b0674ee3da4bf011ab5f5d099f276adcfc1857aed9d47c11c1bf` |
| vpn-agent wheel | `65b9d129564af2a2bd1f42ece87fb5291b3243957400c90c1a15dd92a14739a6` |

Фактические server-side конфиги, приватные ключи и credentials не являются
release artifacts и не копируются в Git.

## Незакрытый объём

Canary подтверждает XHTTP direct, gRPC, VLESS TCP и control plane с публичным
DNS/TLS; реальные URI трёх активных профилей проверены в Happ. XHTTP CDN
отложен по решению оператора. Offsite backup/monitoring и production secret
management остаются обязательными gates в `production-gates.md`.

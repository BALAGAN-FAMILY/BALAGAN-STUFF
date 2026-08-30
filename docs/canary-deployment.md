# Canary deployment report

Дата последней проверки: 30 августа 2026 года.

## Развёрнутые компоненты

| Host role | Компоненты | Сетевой контур |
|---|---|---|
| Core | Nginx, BALAGAN Core, PostgreSQL 16 | `core.balaganet.site:80/443`; application и DB loopback-only |
| VPN canary | Node Agent, четыре vpn-agent, 3x-ui `v3.6.0`, Xray `26.6.27`, Nginx | `neth1.balaganet.site:443` сайт/CDN origin; `:2053` панель; `:8443` XHTTP direct; `:9443` gRPC; `:10443` VLESS TCP; local management API loopback-only |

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
- Node Agent ежедневно проверяет срок своего mTLS-сертификата и за семь дней до
  истечения обновляет его через закрытый Core endpoint. Реальная ротация
  сохранила private key и node identity, после чего WSS автоматически
  переподключился с синхронной revision `84/84`.
- 18 августа новый реальный клиент импортировал в Happ три прямых конфигурации
  и подтвердил рабочее подключение; CDN был включён и подтверждён отдельным
  последующим тестом.
- 20 августа Xray отдельно от панели закреплён на client-matched версии
  `26.6.27`. XHTTP direct переведён из `auto` в наиболее совместимый
  `packet-up`; direct и CDN получили HTTP/2 keepalive 15 секунд и ограниченное
  переиспользование соединений. Предыдущий бинарник, база x-ui и конфиги
  сохранены в timestamped rollback backup.
- После rollout штатный healthcheck проверяет все четыре vpn-agent и четыре
  data-plane listener. Bulk refresh Core успешно переиздал конфиги семи активным
  пользователям: 7/7 команд `succeeded`, 28/28 assignment `active`.
- Внешний Xray `26.6.27` E2E дал HTTP `204` для XHTTP direct, gRPC и VLESS TCP
  с Core host; XHTTP CDN дал HTTP `204` с рабочей станции, где CDN edge доступен.
  С Core host CDN edge недоступен ещё на TCP connect, поэтому эта точка не
  используется как CDN synthetic probe.

## Артефакты canary

| Артефакт | SHA-256 |
|---|---|
| 3x-ui `v3.6.0` AMD64 release | `3c6b72f216ca6acc6c0b99b1f90b629579a483824b6cf744b23aeba28ebf3bd3` |
| Xray `v26.6.27` Linux AMD64 release | `b3e5902d06d6282fe53cfa2fc426058b9aeaa429b2c812e20887cd47f26d08bf` |
| Node Agent wheel | `165419955649b0674ee3da4bf011ab5f5d099f276adcfc1857aed9d47c11c1bf` |
| vpn-agent wheel rollout 20 августа | `5c3e0b8d0d9dcebd3ee8bfccdadd736d6e09bdc7ecc981604f719ccba8934d38` |

Фактические server-side конфиги, приватные ключи и credentials не являются
release artifacts и не копируются в Git.

## Незакрытый объём

Canary и синтетический E2E подтверждают все четыре профиля. Обязательный
оставшийся клиентский gate — проверить в актуальном Happ переход
Wi-Fi -> LTE -> Wi-Fi без ручного переподключения. Профиль ограничивает XHTTP
reuse 60–120 секундами и 120–240 запросами, а inbound проверяют TCP liveness
через keepalive и 30-секундный user timeout. Эти меры ускоряют обнаружение
мёртвого transport, но не могут принудительно перезапустить TUN внутри
приложения. Offsite backup/monitoring и production secret management
остаются обязательными gates в `production-gates.md`.

Локальный node healthcheck повторяет проверку systemd и loopback health до
10 секунд. Это не скрывает длительный отказ, но исключает ложный красный статус,
когда пятиминутный timer совпал с коротким штатным рестартом inbound-агентов.

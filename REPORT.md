# REPORT — production VPN node handoff

Дата: 2026-07-04

## Что было реализовано

- Foreign Core развернут и работает: Backend, PostgreSQL, Telegram Bot, Provisioner, Subscription Hub.
- Первая NL1-нода подключена к новой архитектуре через 3x-ui API.
- Provisioner создает клиентов в 3x-ui и регистрирует `vpn_clients` в Backend.
- Subscription Hub выдает base64 subscription bundle с VLESS Reality URI.
- Исправлена генерация VLESS URI: добавлен обязательный параметр `encryption=none`.
- Старая рабочая DE-нода подключена к новой архитектуре как контрольная нода `eu-de-old`.
- На старой DE-ноде Provisioner штатно создал клиента через 3x-ui API, Backend зарегистрировал клиента, Sub Hub выдал URI.

## Что сейчас полностью работает

- Backend как source of truth для users, subscriptions, vpn_nodes, vpn_clients, provisioning_jobs.
- Provisioner worker:
  - забирает pending jobs;
  - логинится в 3x-ui по CSRF flow;
  - вызывает `/panel/api/clients/add`;
  - читает фактический UUID клиента;
  - регистрирует клиента в Backend.
- Subscription Hub:
  - читает bundle через Backend Internal API;
  - генерирует VLESS Reality URI;
  - возвращает base64 subscription.
- Telegram Bot выдает subscription token.
- NL1 и DE-old доступны по TCP снаружи.
- Xray на обеих нодах слушает свои production ports.

## Что было проверено и исключено

- Backend не является причиной текущей проблемы: клиенты и ноды корректно отражаются в PostgreSQL.
- Provisioner не является причиной текущей проблемы: клиент создается и readback из 3x-ui подтверждает UUID.
- Subscription Hub не является причиной текущей проблемы:
  - URI содержит `security=reality`;
  - `type=tcp`;
  - `fp=chrome`;
  - `sni=www.microsoft.com`;
  - `pbk`;
  - `sid`;
  - `flow=xtls-rprx-vision`;
  - `encryption=none`.
- TCP-путь до NL1 не является причиной:
  - `tcpdump` видит SYN/SYN-ACK/ACK от клиента;
  - внешний `openssl s_client` до `45.128.232.102:8443` получает TLS 1.3 decoy certificate.
- UFW/nftables/iptables/DNAT на NL1 не объясняют проблему:
  - `8443/tcp` разрешен;
  - NAT-таблица пустая;
  - reverse proxy перед Xray не обнаружен.
- Native share link 3x-ui для NL1 не решил проблему.
- Старая DE-нода, подключенная через новый Core, тоже не решила проблему.

## Опровергнутые гипотезы

- Неверный UUID клиента.
- Неверный shortId.
- Неверный public/private Reality key pair.
- Отсутствие `encryption=none` как единственная причина.
- Ошибка только в Sub Hub URI.
- Ошибка только в Provisioner-created client на NL1.
- Ошибка только в конкретной новой NL1 VPS.
- Ошибка TCP/firewall до NL1.

## Единственная оставшаяся проблема

Shadowrocket/iOS подключается к VLESS Reality профилям так, что Xray принимает TCP-соединение, но не получает корректный TLS ClientHello для REALITY.

Первая подтвержденная ошибка Xray:

```text
REALITY: processed invalid connection from <client-ip>:<port>: failed to read client hello
```

На NL1 это воспроизводится для URI из Sub Hub и для native URI из 3x-ui. После подключения старой DE-ноды через новый Core симптом у клиента остался тем же.

## Проведенные эксперименты

- Закоммичен и задеплоен фикс `encryption=none` в Sub Hub.
- Перезапущен только Sub Hub штатным Docker Compose способом.
- Получена новая subscription, импортирована в Shadowrocket.
- Включался Xray debug через 3x-ui template settings и возвращался обратно в `warning`.
- Снимались Xray debug logs, access.log и tcpdump на NL1.
- Проверялись runtime Reality inbound, streamSettings, realitySettings, sniffing, routing, policy.
- Сравнивалась текущая конфигурация с предыдущей рабочей конфигурацией из старого репозитория.
- Получался native share link 3x-ui для NL1 и сравнивался с Sub Hub URI.
- Старая DE-нода `45.9.116.138` подключена к новой архитектуре как `eu-de-old`.
- Provisioner создал клиента на DE-old:
  - email: `22a7d5f4-baec-42bf-80aa-736393db6efb@balagan.vpn`
  - UUID: `3fab4c1f-7749-43e1-9bf5-86581037e3b9`
- Sub Hub выдал URI для DE-old:

```text
vless://3fab4c1f-7749-43e1-9bf5-86581037e3b9@45.9.116.138:443?security=reality&sni=www.microsoft.com&pbk=zcYNXHkSgQAezSLA_Hc_i2QS94OkMMMSHoZdFQ9HIFg&sid=6c1cef265d081b44&fp=chrome&flow=xtls-rprx-vision&encryption=none&type=tcp#Germany%20DE%20Old
```
- Начат, но остановлен пользователем, UI-контроль через 3x-ui web interface для создания manual client на DE-old.

## Функциональный diff runtime старой DE-ноды и новой NL1

- Port:
  - NL1: `8443`
  - DE-old: `443`
- Reality key pair:
  - NL1 public key: `kVLxd0MyxGfAIV1ZxcQwnbdb0v6rMOueCdvUTH0lkiE`
  - DE-old public key: `zcYNXHkSgQAezSLA_Hc_i2QS94OkMMMSHoZdFQ9HIFg`
- shortId:
  - NL1: `48f5776ca83c0baa`
  - DE-old: `6c1cef265d081b44`
- Runtime metadata:
  - NL1 `realitySettings.settings` contains share metadata (`publicKey`, `fingerprint`, `serverName`, `spiderX`).
  - DE-old runtime does not include that nested share metadata.
- Sniffing:
  - NL1 includes `routeOnly:false`.
  - DE-old omits `routeOnly`; effective behavior is equivalent.
- Access log:
  - NL1 has access logging configured.
  - DE-old runtime has access log disabled/none.

No functional server-side mismatch has been proven yet that explains `failed to read client hello`.

## Что делать в следующей сессии

1. Не продолжать менять архитектуру и не переходить на gRPC/WS без доказательства.
2. Завершить manual UI контроль на старой DE-нode:
   - создать клиента именно через web UI 3x-ui;
   - экспортировать native share link;
   - импортировать в Shadowrocket;
   - проверить подключение.
3. Если manual UI client работает:
   - сравнить manual client с Provisioner-created client:
     - UUID;
     - flow;
     - email;
     - enable;
     - limitIp;
     - expiryTime;
     - totalGB;
     - inbound bindings;
     - streamSettings.
4. Если manual UI client тоже не работает:
   - считать Backend/Core/Provisioner/Sub Hub исключенными;
   - перейти к совместимости Shadowrocket iOS ↔ Xray `v26.6.x` ↔ VLESS Reality Vision;
   - проверить версию Shadowrocket и known issues с VLESS/XTLS/REALITY handshake.
5. Главный диагностический маркер следующей сессии:
   - Xray должен либо показать VLESS user session в access/debug log,
   - либо снова зафиксировать `failed to read client hello`.

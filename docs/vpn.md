# VPN-ноды BALAGAN

> **Статус документа:** описание прежнего direct-to-3x-ui контура. Для нового
> MVP применяются `docs/mvp-baseline-and-codex-plan.md` и ADR 0006.

---

## Принцип работы нод

Каждая VPN-нода — отдельный VPS с установленным 3x-ui + Xray.
Ноды регистрируются в Backend через таблицу `vpn_nodes`.
Состав нод (количество, геолокации, IP) определяется при развёртывании
и не хранится в коде или документации репозитория.

Provisioner управляет нодами централизованно.
Нода не знает о существовании других нод.
Нода не содержит бизнес-логики.

---

## Протокол

Все ноды используют единый стек:

```
Protocol:  VLESS
Transport: TCP
TLS:       Reality (XTLS)
Flow:      xtls-rprx-vision
```

Параметры Reality (PBK, SID, SNI, Fingerprint) уникальны для каждой ноды
и хранятся в таблице `vpn_nodes` в PostgreSQL.

---

## Структура 3x-ui на ноде

```
Один inbound per нода:
  Тип:     vless
  Network: tcp
  TLS:     reality

Клиент в inbound = один пользователь BALAGAN.
Идентификатор клиента в 3x-ui: email формата {user_id}@balagan.vpn
```

---

## Добавление новой ноды

1. Создать VPS (минимум 1 CPU / 512 MB RAM).
2. Установить 3x-ui.
3. Создать inbound: VLESS, TCP, Reality. Запомнить Inbound ID.
4. Настроить access.log в Xray (обязательно для limitIp).
5. Добавить запись в таблицу `vpn_nodes` через Backend Admin API или
   операционный SQL на Core.
6. Provisioner автоматически начнёт создавать клиентов на новой ноде
   при следующем reconciliation.

---

## Xray access.log (limitIp)

Для работы ограничения одновременных устройств необходим access.log.

В настройках Xray (3x-ui → Settings → Xray Configs):
```json
{
  "log": {
    "access": "/var/log/xray/access.log",
    "loglevel": "warning"
  }
}
```

Без настроенного access.log ограничение `limitIp` не работает.

---

## Критические особенности 3x-ui

**UUID ротация:**
3x-ui генерирует новый UUID при каждом `update` клиента.
Provisioner после каждого update читает актуальный UUID и обновляет
`vpn_clients.xray_uuid` в PostgreSQL.

**Email (идентификатор клиента):**
Клиент в 3x-ui идентифицируется по `email`, не по UUID.
Формат: `{user_id}@balagan.vpn`. Email не изменяется.

**CSRF:**
Каждый запрос к panel API требует CSRF-токен.
Xray Client получает его при аутентификации и прикладывает к запросам.
Сессия действует 6 часов, при 401/403/404 — автоматический reauth.

---

## Регистрация ноды: обязательные поля

При добавлении ноды в таблицу `vpn_nodes` обязательно указать:

| Поле | Описание |
|---|---|
| name | Уникальный идентификатор (например: `eu-nl-1`) |
| display_name | Название для пользователей (например: `Европа 🌍`) |
| host | IP-адрес VPS |
| xray_port | Порт Xray на VPS |
| panel_url | URL панели 3x-ui |
| panel_inbound_id | ID inbound в 3x-ui |
| reality_pbk | Public key Reality |
| reality_sid | Short ID Reality |
| reality_sni | SNI (домен для маскировки) |
| limit_ip | Максимум устройств (по умолчанию: 2) |

---

## Первая нода: NL1

Статус на 2026-07-04:

- VPS подготовлен на Ubuntu 24.04 LTS.
- Выполнено системное обновление пакетов.
- Установлены базовые зависимости: `curl`, `wget`, `ca-certificates`, `ufw`,
  `fail2ban`, `nginx`, `certbot`, `python3-certbot-nginx`, `jq`, `sqlite3`,
  `socat`, `cron`.
- Включён автозапуск `ssh`, `fail2ban`, `nginx`, `cron`.
- UFW включён с политикой `deny incoming`, `allow outgoing`.
- Открыты только управляющие публичные порты: `22/tcp`, `80/tcp`,
  `443/tcp`, `443/udp`.
- Проверен reboot: базовые сервисы стартуют автоматически.
- Установлен 3x-ui `v3.4.2` с SQLite backend.
- 3x-ui управляет локальным Xray; сервис `x-ui` включён в автозапуск.
- Создан inbound через официальный 3x-ui API:
  - protocol: `vless`
  - transport: `tcp`
  - security: `reality`
  - port: `8443`
  - inbound id: `1`
  - tag: `balagan-nl1-reality-8443`
- Xray access log включён через 3x-ui Xray Settings API:
  `/var/log/xray/access.log`.
- UFW дополнительно открыл `8443/tcp` и `8443/udp` для VPN-трафика.
- Настроен nginx reverse proxy для панели `panel.nl1.balaganet.ru`.
- DNS A-запись `panel.nl1.balaganet.ru` указывает на первую ноду.
- Выпущен Let's Encrypt сертификат для `panel.nl1.balaganet.ru`.
- Панель доступна по постоянному HTTPS-домену:
  `https://panel.nl1.balaganet.ru/<x-ui-base-path>/`.
- Проверено: nginx отдаёт страницу входа 3x-ui по HTTPS, TLS verification
  проходит успешно.
- Проверено автопродление: `certbot renew --dry-run
  --no-random-sleep-on-renew` завершился успешно.
- Клиентский mTLS-сертификат Node Agent проверяется ежедневным systemd timer и
  автоматически ротируется через защищённый endpoint Core за семь дней до
  истечения. Локальный private key при этом не меняется и не передаётся Core.
- Нода зарегистрирована в production Backend как `eu-nl-1`.
- Provisioner с Foreign Core успешно выполняет CRUD через официальный API
  3x-ui на `panel.nl1.balaganet.ru`.
- Production Provisioner создал тестового клиента в inbound `1` через API
  3x-ui и записал результат в Backend.
- Subscription Hub вернул валидный VLESS Reality bundle для активного
  production token.
- Полный production E2E проверен:
  Telegram Bot -> Backend -> Provisioner -> 3x-ui -> Xray -> Subscription Hub.

Операционные параметры первой ноды, которые нужны для регистрации в Backend,
хранятся на VPS в:

```text
/root/balagan/nl1-node-public.env
```

Файл содержит только параметры, необходимые для `vpn_nodes`
(`panel_url`, `panel_inbound_id`, `xray_port`, Reality public key/short id
и т.п.). Panel credentials остаются в `/etc/x-ui/install-result.env` и должны
попасть только в runtime `.env` Provisioner, не в Git.

Домен панели:

```text
panel.nl1.balaganet.ru
```

Текущая архитектура остаётся без Node Agent: Provisioner напрямую работает
с официальным API 3x-ui на ноде.

Прямое изменение SQLite базы 3x-ui не используется. Inbound, клиенты и
настройки ноды должны изменяться только через официальный API 3x-ui.

## Production Reality диагностика от 2026-07-04

Статус: Core, Provisioner, Sub Hub и 3x-ui CRUD работают, но пользовательский
VPN-трафик через VLESS Reality пока не проходит.

Проверено:

- Sub Hub генерирует VLESS URI с `encryption=none`.
- UUID, shortId, publicKey, flow, SNI, inbound и клиент в runtime Xray
  совпадают с данными Backend.
- Xray на NL1 слушает `0.0.0.0:8443`.
- TCP доходит до NL1: tcpdump видит `SYN/SYN-ACK/ACK` от клиента.
- UFW разрешает `8443/tcp`; NAT/reverse proxy перед Xray не обнаружен.
- Внешний `openssl s_client` до `45.128.232.102:8443` получает TLS 1.3
  decoy certificate `www.microsoft.com`, что подтверждает рабочий TCP path
  до Xray/REALITY.
- Native 3x-ui share link для NL1 не решил проблему.

Первая подтвержденная ошибка Xray во время подключения клиента:

```text
REALITY: processed invalid connection from <client-ip>:<port>: failed to read client hello
```

Это происходит до VLESS user session. В `access.log` пользовательская VLESS
сессия не появляется.

### Контрольная старая DE-нода

Старая рабочая DE-нода `45.9.116.138` была подключена к новой архитектуре как
контрольная нода `eu-de-old`, без переноса её конфигурации на NL1.

Факты:

- 3x-ui старой ноды доступна на `http://45.9.116.138:2053`.
- Runtime Xray старой ноды слушает `0.0.0.0:443`.
- Inbound: VLESS + TCP + Reality, inbound id `1`.
- Reality:
  - SNI: `www.microsoft.com`
  - shortId: `6c1cef265d081b44`
  - public key: `zcYNXHkSgQAezSLA_Hc_i2QS94OkMMMSHoZdFQ9HIFg`
  - flow: `xtls-rprx-vision`
- Provisioner штатно создал клиента через 3x-ui API.
- Backend зарегистрировал `vpn_client`.
- Sub Hub выдал URI старой ноды в production subscription.

Контрольный клиент старой ноды, созданный Provisioner:

```text
vless://3fab4c1f-7749-43e1-9bf5-86581037e3b9@45.9.116.138:443?security=reality&sni=www.microsoft.com&pbk=zcYNXHkSgQAezSLA_Hc_i2QS94OkMMMSHoZdFQ9HIFg&sid=6c1cef265d081b44&fp=chrome&flow=xtls-rprx-vision&encryption=none&type=tcp#Germany%20DE%20Old
```

Результат пользовательского контроля: старая DE-нода через новую архитектуру
тоже не заработала. Это снижает вероятность дефекта, локализованного только в
NL1.

Следующий обязательный контроль: создать нового тестового клиента на старой
DE-ноде именно через web UI 3x-ui, экспортировать native share link и проверить
его в клиенте. Если manual UI client работает, сравнить его с клиентом,
созданным Provisioner. Если manual UI client тоже не работает, искать проблему
в Xray/3x-ui/Reality/client compatibility, а не в Backend/Core.
# Отключение отсутствующего клиента

`user.disable` идемпотентен: если x-ui успешно вернул существующий inbound
с корректным списком клиентов, но нужного UUID в нём нет, доступ уже отсутствует.
Адаптер возвращает успех без создания клиента, привязки или изменения настроек.
Это позволяет завершать перенос приостановленных подписок, которые ранее
не были добавлены к новым инбаундам.

Отсутствующий inbound, некорректный список клиентов и ошибки API остаются
ошибками. Включение отсутствующего клиента также возвращает 404. После обновления
адаптеров ранее неуспешные команды нужно повторить через Core с новым command ID
и revision: Node Agent сохраняет результат прежней команды в своём журнале.

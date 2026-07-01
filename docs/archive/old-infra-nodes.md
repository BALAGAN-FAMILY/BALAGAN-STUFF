# Архив: конфигурация нод старого проекта BalagaVPN

> Документ создан для исторической справки в рамках аудита.
> Данная инфраструктура принадлежит старому проекту BalagaVPN.
> В новом проекте BALAGAN эти ноды не используются.
> Ноды нового проекта регистрируются через Backend в таблице `vpn_nodes`.

---

## Core Server (старый)

НЕ используется в новом проекте. Для справки при миграции.

```
IP:  45.149.234.66
ОС:  Ubuntu 24.04.4 LTS
CPU: 2 vCPU Intel Xeon Platinum 8260
RAM: 2 GB
SSD: 20 GB
SSH: root (ключ id_ed25519)
```

Установленное ПО на старом сервере (к началу аудита):
- Docker 29.6.1, Compose v5.2.0
- PostgreSQL 16.14 (контейнер balagan_postgres)
- UFW, Fail2Ban

PostgreSQL credentials (старый сервер):
```
POSTGRES_DB=balagan
POSTGRES_USER=balagan
POSTGRES_PASSWORD=cWpNeRcWJwmEJHZ1kZLKPZLm5uj4FSl4
```

---

## NL-нода (старый проект BalagaVPN)

```
IP:           185.74.46.72
Panel:        http://185.74.46.72:2053
Xray Port:    8443
Inbound ID:   1
Reality PBK:  9Vyk6rSpbc-79KS96XQtUllBrn9PCTXuAjGmZdFNaGo
Reality SID:  56c08323c7147423
SNI:          www.microsoft.com
Fingerprint:  chrome
Flow:         xtls-rprx-vision
```

## DE-нода (старый проект BalagaVPN)

```
IP:           45.9.116.138
Panel:        http://45.9.116.138:2053
Xray Port:    443
```

---

## Примечания по старым нодам

- NL: имя inbound в 3x-ui — "Test-8443" (признак переустановки).
- DE: access.log не был настроен → limitIp не работал.
- UUID в balagan-sub.db не совпадал с UUID в 3x-ui (рассинхрон от UUID-ротации при update).
- 17 пользователей в bot.db vs 13 клиентов в 3x-ui NL.
- Marzban деактивирован 10 июня 2026, после чего subscription URL стал недоступен.

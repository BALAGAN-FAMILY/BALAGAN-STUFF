# Provisioner BALAGAN

Фоновый worker. Единственный компонент, взаимодействующий с VPN-нодами.  
Не является HTTP-сервером. Не открывает порты.

---

## Структура

```
provisioner/
├── app/
│   ├── main.py        ← asyncio event loop, запуск worker + reconciler
│   ├── config.py      ← pydantic-settings
│   ├── worker.py      ← основной цикл: polling jobs каждые 5 сек
│   ├── reconciler.py  ← периодическая сверка нод (каждые 30 мин)
│   └── xray_client/
│       ├── client.py      ← HTTP-клиент к 3x-ui (auth, CRUD)
│       ├── models.py      ← 3x-ui DTO
│       └── exceptions.py
├── tests/
├── Dockerfile
└── pyproject.toml
```

---

## Как работает Worker

```
Каждые 5 секунд:
  GET /internal/v1/jobs/pending (Backend)
  
  Для каждого job:
    PATCH /internal/v1/jobs/{id} status=in_progress
    
    Выполнить операцию на ноде (xray_client):
      create       → POST /panel/api/clients/add
      update_expiry→ POST /panel/api/clients/update/{email}
      enable       → POST /panel/api/clients/update/{email} enable=true
      disable      → POST /panel/api/clients/update/{email} enable=false
      delete       → POST /panel/api/clients/del/{email}
      sync         → GET + сравнение + update если нужно
    
    Успех:
      PATCH /internal/v1/vpn-clients/{id} xray_uuid, last_synced_at
      PATCH /internal/v1/jobs/{id} status=completed
    
    Ошибка:
      attempts++
      if attempts < max_attempts:
        scheduled_at = now() + backoff
        PATCH /internal/v1/jobs/{id} status=pending
      else:
        PATCH /internal/v1/jobs/{id} status=failed, error_message
```

---

## Как работает Reconciler

```
Каждые 30 минут, для каждой активной ноды:
  GET /internal/v1/subscription-bundle/all (Backend) — все активные клиенты
  xray_client.list_clients(inbound_id) — реальный список на ноде
  
  Сравнение:
    В PostgreSQL active, нет на ноде → job operation=create
    На ноде enabled, в PostgreSQL expired → job operation=disable
    expires_at расходится → job operation=update_expiry
    xray_uuid изменился → PATCH /internal/v1/vpn-clients/{id}
  
  Все исправления через provisioning_jobs (не напрямую).
```

---

## Xray Client

Взаимодействие с 3x-ui:

```
Аутентификация:
  GET <panel_url>/          → cookie + CSRF из <meta name="csrf-token">
  POST <panel_url>/login    → JSON + X-Csrf-Token header
  Сессия действует 6 часов.
  Auto-reauth при 401/403/404.

CRUD:
  GET  /panel/api/inbounds/get/{id}           → конфиг inbound
  POST /panel/api/clients/add                  → {"client":{...}, "inboundIds":[N]}
  POST /panel/api/clients/update/{email}       → обновление клиента
  POST /panel/api/clients/del/{email}          → удаление
  GET  /panel/api/clients/traffic/{email}      → статистика
```

**Критические особенности 3x-ui:**
- UUID ротируется при каждом update. После update — получить новый UUID и обновить PostgreSQL.
- `add` также генерирует UUID на стороне сервера. После add — получить UUID из ответа.
- Без настроенного access.log — limitIp не работает.

---

## Изоляция ошибок

- Ошибка на DE-ноде не прерывает обработку NL.
- Retry с экспоненциальным backoff: 5s → 30s → 5min.
- После max_attempts — job в `failed`, сигнал в audit_log.
- При перезапуске Provisioner — pending jobs остаются в PostgreSQL.

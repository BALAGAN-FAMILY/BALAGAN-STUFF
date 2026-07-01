# Provisioner BALAGAN

Фоновый worker. Единственный компонент, взаимодействующий с VPN-нодами.  
Не является HTTP-сервером. Не открывает порты.

---

## Структура

```
provisioner/
├── app/
│   ├── main.py           ← asyncio.run(main()): recover → worker + reconciler
│   ├── config.py         ← Settings (BACKEND_URL, POLL_INTERVAL, RECONCILE_INTERVAL)
│   ├── backend_client.py ← HTTP-клиент к Backend Internal API (httpx AsyncClient)
│   ├── worker.py         ← основной цикл: poll jobs каждые 5 сек
│   ├── reconciler.py     ← сверка нод каждые 30 мин + прогон при старте
│   └── xray_client/
│       ├── client.py         ← HTTP к 3x-ui: auth, CRUD
│       ├── models.py         ← Request/Response DTO для 3x-ui API
│       └── exceptions.py     ← XrayAuthError, XrayClientNotFoundError, etc.
├── tests/
├── Dockerfile
└── pyproject.toml
```

---

## Запуск

```python
async def main():
    await recover_stale_jobs()   # сбросить in_progress → pending
    await run_reconciler_once()  # немедленный прогон reconciler
    await asyncio.gather(
        run_worker(),
        run_reconciler_loop(),
    )
```

---

## Worker: цикл обработки jobs

```
Каждые 5 секунд:
  jobs = GET /internal/v1/jobs/pending?limit=10
  
  Для каждого job (параллельно, с изоляцией по нодам):
  
    PATCH /internal/v1/jobs/{id} { status: "in_progress", started_at: now() }
    
    Выполнить операцию (xray_client):
    
      create        → add_client(email, expires_at, limit_ip)
                      ← получить xray_uuid из ответа 3x-ui
      
      update_expiry → update_client(email, expires_at=new_ts)
                      ← 3x-ui ротирует UUID: получить новый xray_uuid
      
      enable        → update_client(email, enabled=True)
                      ← получить xray_uuid (может ротироваться)
      
      disable       → update_client(email, enabled=False)
      
      delete        → delete_client(email)
      
      sync          → get_client(email) → сравнить с payload → update если нужно
    
    Успех:
      if xray_uuid изменился:
        PATCH /internal/v1/vpn-clients/{vpn_client_id} { xray_uuid, last_synced_at }
      PATCH /internal/v1/jobs/{id} { status: "completed", completed_at: now() }
    
    Ошибка сети / 3x-ui:
      attempts += 1
      if attempts < max_attempts:
        backoff = [10s, 30s, 300s][attempts-1]
        PATCH /internal/v1/jobs/{id} { status: "pending", scheduled_at: now+backoff, attempts }
      else:
        PATCH /internal/v1/jobs/{id} { status: "failed", error_message }
```

### Backoff

| Попытка | Задержка перед следующей |
|---|---|
| 1 | 10 секунд |
| 2 | 30 секунд |
| 3 → failed | 5 минут (потом failed) |

### Изоляция ошибок

Ошибка при обработке одной ноды не прерывает обработку другой.  
`asyncio.gather(..., return_exceptions=True)` — каждая нода независима.

---

## Reconciler: сверка нод

```
Каждые 30 минут (и один раз при старте):

  Для каждой vpn_node WHERE is_active = TRUE:

    expected = GET /internal/v1/vpn-clients/active?node_id={id}
    [{ user_id, vpn_client_id, xray_email, expires_at, is_enabled }]
    Источник: пользователи с ACTIVE подпиской

    actual = xray_client.list_clients(inbound_id)
    [{ email, uuid, enable, expiryTime }]
    Источник: реальное состояние 3x-ui

    expected_emails = { c.xray_email for c in expected }
    actual_emails   = { c.email      for c in actual   }

    missing_on_node = expected_emails - actual_emails
      → INSERT provisioning_job { operation=create }

    extra_on_node = actual_emails - expected_emails
      → INSERT provisioning_job { operation=disable }  (не delete)

    for common in expected_emails ∩ actual_emails:
      exp = expected[email]
      act = actual[email]

      if abs(exp.expires_at - act.expiryTime) > 60 сек:
        → INSERT provisioning_job { operation=update_expiry }

      if exp.xray_uuid != act.uuid:
        → PATCH /internal/v1/vpn-clients/{id} { xray_uuid: act.uuid }
        (без job — прямая синхронизация UUID, 3x-ui является истиной в UUID)

    Ошибка доступа к ноде:
      → лог ошибки, продолжить следующую ноду

    audit_log { action='reconciler.node.completed',
                metadata={ node_id, created, disabled, updated, uuid_synced } }
```

---

## Восстановление после сбоя

```
Provisioner упал в момент выполнения job:
  job.status = 'in_progress', job.started_at = T₀

Provisioner перезапустился в T₁:

  recover_stale_jobs():
    GET /internal/v1/jobs/stale
    ← jobs WHERE status='in_progress' AND started_at < now() - 10min

    Для каждого:
      PATCH /internal/v1/jobs/{id} { status='pending', started_at=null }

  run_reconciler_once():
    Немедленный полный прогон reconciler
    Поймает все расхождения, накопленные за downtime

  Далее: обычный worker + reconciler loop
```

3x-ui операции идемпотентны: `create` с уже существующим email не сломает систему — reconciler поймает и исправит.

---

## Xray Client: взаимодействие с 3x-ui

```
Аутентификация:
  GET <panel_url>/                      → cookie + CSRF из <meta name="csrf-token">
  POST <panel_url>/login  JSON + X-Csrf-Token header
  Сессия действует 6 часов.
  Auto-reauth при 401/403/404.

CRUD:
  GET  /panel/api/inbounds/get/{id}        → конфиг inbound, список клиентов
  POST /panel/api/clients/add              → { client: {...}, inboundIds: [N] }
  POST /panel/api/clients/update/{email}   → обновление клиента
  POST /panel/api/clients/del/{email}      → удаление
  GET  /panel/api/clients/traffic/{email}  → статистика трафика
```

### Критические особенности

**UUID ротация:**  
3x-ui генерирует новый UUID при каждом `update`. После любого `update` — читать
актуальный UUID из ответа и обновлять `vpn_clients.xray_uuid` в PostgreSQL.

**Email — стабильный идентификатор:**  
Клиент в 3x-ui идентифицируется по `email`, не UUID.  
Формат: `{user_id}@balagan.vpn`. Email никогда не меняется.

**CSRF:**  
Каждый запрос к panel API требует CSRF-токен.  
Xray Client получает его при аутентификации и прикладывает к каждому запросу.

**limitIp:**  
Работает только если в Xray настроен `access.log`.  
Без access.log — лимит устройств не применяется (см. docs/vpn.md).

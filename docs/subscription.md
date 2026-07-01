# Subscription Hub BALAGAN

Stateless HTTP-сервис. Выдаёт subscription-ссылки пользователям.  
Порт: `2097` (открыт наружу).

---

## Структура

```
sub_hub/
├── app/
│   ├── main.py           ← FastAPI, один endpoint
│   ├── config.py
│   └── backend_client.py ← HTTP GET /internal/v1/subscription-bundle/{token}
├── tests/
├── Dockerfile
└── pyproject.toml
```

---

## Endpoint

```
GET /sub/{token}
```

Возвращает `Content-Type: text/plain`, base64-encoded список VLESS URI.

Заголовки ответа:
```
profile-title: BALAGAN
subscription-userinfo: upload=0; download=0; total=...
profile-update-interval: 4
```

---

## Поток данных

```
Клиентское приложение
    ↓ GET /sub/{token}
Sub Hub
    ↓ GET /internal/v1/subscription-bundle/{token}
Backend
    ↓ Ищет token в subscription_tokens → user_id
    ↓ Проверяет active subscription
    ↓ Читает vpn_clients JOIN vpn_nodes для этого user_id
    ↑ Возвращает список { node, xray_uuid, host, port, reality_params }
Sub Hub
    ↓ Строит VLESS URI для каждой ноды
    ↑ Возвращает base64(uri1\nuri2\n...)
Клиентское приложение
    Показывает ноды пользователю
```

---

## Формат VLESS URI

```
vless://{xray_uuid}@{host}:{port}?
  security=reality
  &sni={reality_sni}
  &pbk={reality_pbk}
  &sid={reality_sid}
  &fp={reality_fp}
  &flow={flow}
  &type=tcp
#{remark}
```

Пример (с плейсхолдерами):
```
vless://{xray_uuid}@{node_host}:{node_port}?
  security=reality&sni={reality_sni}
  &pbk={reality_pbk}&sid={reality_sid}
  &fp=chrome&flow=xtls-rprx-vision&type=tcp#{display_name}
```

---

## Правила

- Sub Hub не хранит данные. Все данные от Backend.
- Sub Hub не знает о 3x-ui, Xray, нодах напрямую.
- При недоступности Backend → 503 (Sub Hub не кеширует).
- Subscription-ссылка стабильна: `http://<core-server-ip>:2097/sub/{token}`.
  Пользователь импортирует её один раз и обновляет при необходимости.

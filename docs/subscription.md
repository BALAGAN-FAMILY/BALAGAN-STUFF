# Subscription Hub BALAGAN

Stateless HTTP-сервис. Выдаёт subscription-ссылки пользователям.  
Порт: `2097` (открыт наружу).

---

## Структура

```
sub_hub/
├── app/
│   ├── main.py           ← FastAPI, один роутер
│   ├── config.py         ← Settings (BACKEND_INTERNAL_URL)
│   ├── router.py         ← GET /sub/{token}
│   ├── backend_client.py ← GET /internal/v1/subscription-bundle/{token}
│   └── uri_builder.py    ← build_vless_uri(node_data, xray_uuid) → str
├── tests/
├── Dockerfile
└── pyproject.toml
```

---

## Endpoint

```
GET /sub/{token}
```

### Логика

```
1. backend_client.get_bundle(token)
   → если 404: return 404 (токен не существует)
   → если нет активной подписки: return 403

2. Для каждой ноды в bundle:
   uri = uri_builder.build_vless_uri(node, xray_uuid)

3. content = "\n".join(uris)
4. body = base64.b64encode(content.encode()).decode()

5. return Response(
     body,
     media_type="text/plain; charset=utf-8",
     headers={
       "profile-title": "BALAGAN VPN",
       "subscription-userinfo": f"upload=0; download=0; total=0; expire={unix_ts}",
       "profile-update-interval": "4",
     }
   )
```

### Формат VLESS URI

```
vless://{xray_uuid}@{host}:{xray_port}
  ?security=reality
  &sni={reality_sni}
  &pbk={reality_pbk}
  &sid={reality_sid}
  &fp={reality_fp}
  &flow={flow}
  &type=tcp
  #{display_name}
```

Пример с плейсхолдерами:
```
vless://{xray_uuid}@{node_host}:{node_port}?security=reality
  &sni={reality_sni}&pbk={reality_pbk}&sid={reality_sid}
  &fp=chrome&flow=xtls-rprx-vision&type=tcp#{display_name}
```

---

## Backend Internal API (для Sub Hub)

```
GET /internal/v1/subscription-bundle/{token}
```

Логика в Backend:
```
1. SELECT token WHERE token = {token} AND is_active = TRUE
   → если нет: 404
2. SELECT subscription WHERE user_id = token.user_id AND status = 'active'
   → если нет: 403
3. SELECT vpn_clients JOIN vpn_nodes
   WHERE vpn_clients.user_id = user_id
     AND vpn_nodes.is_active = TRUE
     AND vpn_clients.is_enabled = TRUE
4. Вернуть:
   {
     user_id,
     expires_at,
     nodes: [{
       display_name, host, xray_port,
       reality_pbk, reality_sid, reality_sni,
       reality_fp, flow,
       xray_uuid
     }]
   }
```

---

## Токены

Токен — UUID, хранится в `subscription_tokens.token`.  
Генерируется при первой регистрации пользователя (`POST /api/v1/users`).

**Ревокация токена** (пользователь хочет новую ссылку):
```
UPDATE subscription_tokens SET is_active=FALSE, revoked_at=now()
  WHERE user_id = X AND is_active = TRUE
INSERT subscription_tokens { user_id, token=new_UUID(), is_active=TRUE }
```

Partial unique index `WHERE is_active = TRUE` гарантирует:
- один активный токен на пользователя
- история старых токенов сохраняется

---

## Правила

- Sub Hub не хранит данные. Все данные — от Backend.
- Sub Hub не знает о 3x-ui и VPN-нодах напрямую.
- При недоступности Backend → 503 (Sub Hub не кеширует).
- Sub Hub stateless: при рестарте немедленно готов к работе.
- Subscription-ссылка стабильна: пользователь импортирует один раз.
  При ревокации токена — нужно переимпортировать новую ссылку.

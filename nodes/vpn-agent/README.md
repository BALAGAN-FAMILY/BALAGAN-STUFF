# Legacy vpn-agent v0

Сохранённый Python 3.12 inbound runtime adapter. Один процесс управляет одним
inbound x-ui и предоставляет frozen loopback HTTP API, описанный в
`contracts/legacy-v0.json`.

Node Agent использует один generic adapter `legacy_vpn_agent_v0`; Core и Node
Agent не знают XHTTP/CDN/gRPC parameters. Legacy heartbeat направляется в
локальный compatibility endpoint Node Agent и не является источником состояния.

В runtime готовый URI берётся из native endpoint 3x-ui
`GET /panel/api/clients/links/{email}` — того же источника, который панель
использует для Copy URL и QR. vpn-agent выбирает ссылку своего inbound по UUID,
public port и transport type; если 3x-ui не вернул точное совпадение, команда
завершается ошибкой и не публикует самостоятельно реконструированный URI.
Единственное исключение — профиль `xhttp-cdn`: native endpoint 3x-ui не умеет
представить внешний CDN host/port и его дополнительные XHTTP-параметры, поэтому
для этого профиля URI собирается из валидированного inbound descriptor через
`uri_builder.py`. Для остальных профилей descriptor fallback запрещён.

Локальные тесты:

```bash
python3.12 -m venv .venv
.venv/bin/pip install -e './nodes/vpn-agent[dev]'
.venv/bin/pytest nodes/vpn-agent/tests nodes/ansible/tests
```

Реальные generated URI canary-ноды для XHTTP direct, gRPC TLS и VLESS TCP +
REALITY проверены новым клиентом в Happ 18 августа 2026 года. Обезличенные
fixtures сохраняют статус `HAPP_IMPORT_NOT_VERIFIED`, потому что проверка
fixtures и проверка production URI — разные evidence.

CDN fixture воспроизводит архивный Happ URI: `flow=` остаётся пустым, path
равен `/api-test`, `extra` кодируется дважды и содержит `packet-up`, `OPTIONS`
и padding options. UUID в fixture синтетический; в runtime vpn-agent подставляет
стабильный UUID пользователя, полученный от Core через Node Agent.

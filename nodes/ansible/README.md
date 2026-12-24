# Node Ansible

Для обновления действующей ноды начните с [проверки на одной ноде](../../docs/canary-deployment.md).
Для замены VPS используйте [сценарий worker](../../docs/node-rotation.md).
Состав входов в инвентаре конкретной ноды определяет набор локальных проверок.
[Справочник профилей](../../docs/vpn.md)

Роль разворачивает несколько экземпляров legacy `vpn-agent` на уникальных
loopback ports и создаёт descriptors для единого Node Agent.

Безопасные свойства:

- SSH host key checking включён;
- исходники агентов передаются с controller и собираются локальным Docker;
- management API слушают только `127.0.0.1`;
- секрет находится в Ansible Vault и не записывается в обычные vars;
- rollout использует `serial: 1`, `max_fail_percentage: 0`;
- inbound создаются и обновляются идемпотентно через локальный x-ui API;
- каждый REALITY target до изменения inbound проверяется через `xray tls ping`
  на TLS 1.3 и через OpenSSL на ALPN `h2`;
- target с подтверждённым отказом полноценного REALITY handshake блокируется
  denylist даже тогда, когда обычные TLS/H2-проверки проходят;
- playbook не исполняет remote shell из Core.

`ensure_xui_inbounds.py` выполняется локально на VPN-ноде как часть Ansible
шага 05. Нужные `python3.12` и `python3.12-venv` устанавливаются шагом 01;
ручная установка Python или ручное создание inbound в панели не требуются.

Одна нода использует одно DNS-имя. Сайт занимает `443/tcp`, публичная панель
3x-ui — `2053/tcp`, XHTTP direct — `8443/tcp`, gRPC TLS — `9443/tcp`, VLESS
TCP+REALITY — `10443/tcp`, Hysteria2 TLS — `5443/udp`, Trojan gRPC TLS —
`6443/tcp`. Внутренний HTTP x-ui доступен только на
`127.0.0.1:2054`; CDN-профиль по умолчанию выключен.

Роль `node_web` задаёт для Nginx `worker_connections: 8192` и
`worker_rlimit_nofile`/systemd `LimitNOFILE: 32768`. Это общий предел
одновременных соединений процесса, а не лимит на IP и не резервирует RAM или
CPU. Он нужен потому, что TLS-маршрутизация через Nginx создаёт дополнительные
локальные соединения к Xray. Предел на IP для `443/tcp` не применяется: CDN
может объединять множество пользователей за одним edge IP. Значения можно
переопределить приватными vars `node_nginx_worker_connections` и
`node_nginx_worker_rlimit_nofile`; для нового systemd-предела нужен следующий
контролируемый запуск Nginx.

Все пять пользовательских профилей описываются в приватном `node.yml` и
идемпотентно создаются ролью `xui_inbounds`. Для Hysteria2 роль генерирует и
сохраняет salamander password в закрытом state-файле, а для Trojan — стабильное
случайное имя gRPC service. Эти значения повторно используются при следующих
запусках Ansible и не попадают в Git. Legacy adapter использует UUID Core как
`auth` Hysteria2 или `password` Trojan и получает итоговую ссылку через native
share API 3x-ui.

Из архива `vpn-ansible (1).zip` добавлена отдельная роль `xhttp_proxy` для
CDN/XHTTP reverse proxy. Она принимает только loopback upstreams, не содержит
production inventory и требует заранее выпущенный TLS-сертификат. При
`xhttp_proxy_enabled: true` роль включается в штатный шаг `03-nginx.yml`, не
заменяя сайт основного домена: два HTTPS virtual host совместно используют
Nginx `443/tcp` и разделяются по SNI.

Архивно-совместимый CDN-профиль использует `/api-test`, локальный Xray
`127.0.0.1:8003`, transport mode `packet-up` и преобразование `OPTIONS` в
`POST` перед origin. Клиентский URI содержит дважды percent-encoded `extra` с
padding-параметрами. В Xray числовой `scMaxBufferedPosts` передаётся как integer
`30`, а пустые числовые значения не передаются: строки `"30"` и `""` не
принимаются актуальной схемой Xray.

Для `xhttp-cdn` роль `xui_inbounds` записывает `externalProxy` с публичным
HTTPS-адресом, SNI, fingerprint и ALPN из `inbound.client`. Значение
`uplinkHTTPMethod: OPTIONS` должно находиться также в `inbound.xhttp`, а не
только в `inbound.client.extra`: иначе native share URI 3x-ui его теряет и
клиентское соединение через CDN не работает. Актуальный CDN adapter использует
native share URI 3x-ui без локальной сборки ссылки. При обновлении действующей
ноды нужно сохранить список клиентов
inbound, проверить итоговый URI и выполнить пробное подключение Xray-клиентом
до замены контейнера агента. Приватный `node.yml` должен содержать те же
значения; для старого inventory роль по умолчанию ставит CDN uplink в
`OPTIONS`, чтобы следующий Ansible rollout не вернул прежние настройки.

3x-ui и Xray закреплены независимо: панель остаётся на `3.6.0`, а бинарник
Xray — на client-matched версии `26.6.27` с обязательной SHA-256 проверкой.
Перед заменой сохраняются база x-ui и предыдущий бинарник Xray. Это исключает
неявное обновление core вместе с панелью и даёт быстрый rollback.

XHTTP direct и CDN публикуются в `packet-up`, поскольку этот режим имеет
наибольшую совместимость с клиентами. В клиентском `extra` заданы ограниченный
размер POST, 15-секундный HTTP/2 keepalive, ротация после 120–240 запросов и
срок повторного использования соединения 60–120 секунд. На всех inbound также
включены TCP keepalive (idle 30 секунд, interval 15 секунд) и TCP user timeout
30 секунд. Это быстрее освобождает соединение со старым IP после перехода
Wi-Fi/LTE, но не может заставить само приложение перезапустить VPN/TUN, поэтому
ручная проверка handoff в Happ остаётся production gate.

Для включения CDN в приватных vars нужны:

```yaml
node_tls_additional_domains:
  - cdn-vpn-node.example
xhttp_proxy_enabled: true
xhttp_proxy_origin_alias_enabled: false
xhttp_proxy_domain: cdn-vpn-node.example
xhttp_proxy_tls_certificate: /etc/letsencrypt/live/vpn-node.example/fullchain.pem
xhttp_proxy_tls_private_key: /etc/letsencrypt/live/vpn-node.example/privkey.pem
```

До запуска DNS обоих имён должен вести к нужному edge/origin path, а сертификат
по указанному пути должен включать CDN-имя в SAN. Edge-сертификат в кабинете CDN
не заменяет origin-сертификат при TLS-проверке между CDN и нодой.

Если CDN-провайдер заменяет HTTP `Host` на имя origin (например, на основной
домен ноды), отдельный CDN virtual host не увидит запрос. В таком случае в
приватных vars включается `xhttp_proxy_origin_alias_enabled: true`: только
объявленные XHTTP paths добавляются в основной HTTPS vhost, а сайт продолжает
обслуживать все остальные пути как прежде.

`node_agent` и все экземпляры `vpn-agent` собираются и запускаются единым
Docker Compose-проектом `/opt/balagan/node/docker-compose.yml`. Контейнеры
работают с UID/GID `10001`, используют host network только для loopback API
x-ui и не публикуют дополнительные порты Docker. `x-ui` остаётся отдельным
systemd-сервисом.

При добавлении агента на уже работающую ноду можно включить
`vpn_agent_preserve_local_token: true`. Роль тогда сохраняет существующий
локальный токен совместимости и пересобирает только образ `vpn-agent`: Node
Agent продолжает работу и сам замечает новый descriptor не позднее следующего
сканирования каталога.

Если у ноды есть legacy inbound, которым пока управляет не этот репозиторий,
используется `playbooks/add-xhttp-yandex-cloudflare.yml`. В приватных vars
`xui_inbound_instances` содержит только новый inbound для безопасного создания
в x-ui, а `vpn_agent_deployment_instances_template` — полный набор уже работающих и
нового адаптеров. Playbook переносит выделенный x-ui ID нового inbound в
конфигурацию его адаптера. Так Ansible не перезаписывает transport-настройки legacy
inbound в x-ui, но хранит полный состав локальных адаптеров декларативно.

Для Yandex CDN origin на Cloudflare Tunnel используется
`playbooks/configure-yandex-cdn-origin.yml`. Он добавляет отдельный HTTP-only
virtual host на `127.0.0.1:8080`; upstream всегда loopback-only, а остальные
пути отвечают `404`. Публичный TLS завершается до него на Cloudflare и Yandex
CDN, поэтому сертификат на origin для этого маршрута не требуется.

Если Xray слушает скрытый путь, `yandex_cdn_origin_public_path` добавляет один
точный публичный alias и переписывает его URI на `yandex_cdn_origin_path` перед
loopback upstream. Query-строка сохраняется — это важно для XHTTP session/seq
параметров. Alias и скрытый путь обязаны различаться.

Для CDN-inbound в `vpn_agent_instances` следует объявлять `public_probe`:

```yaml
public_probe:
  url: https://cdn-vpn-node.example/api-test
  expected_status: 400
  timeout_seconds: 8
  cache_seconds: 15
```

Это отрицательная проверка: оператор сначала фиксирует фактический ответ
обычного HTTP-запроса к XHTTP (обычно `400` или `404`) в `expected_status`.
Агент проверяет полный путь DNS → CDN → tunnel → Nginx → Xray. При ином статусе
его `/health` возвращает `503`; Node Agent публикует inbound как `degraded`, и
Core не назначает такой inbound новым подпискам. Уже опубликованные ссылки не
переписываются и могут восстановиться сами после следующей успешной проверки.

На UK-туннеле маршруты управляются локальным `cloudflared`, а не Dashboard.
`playbooks/configure-yandex-cloudflared-ingress.yml` вставляет только маршрут
Yandex перед завершающим `http_status:404`, валидирует ingress и перезапускает
`cloudflared` после изменения. CNAME hostname в DNS Cloudflare должен указывать
на tunnel ID UK-ноды.

Enrollment выполняется одноразовой командой внутри контейнера только при
отсутствии `node-id`; identity и SQLite journal сохраняются в bind mount
`/var/lib/balagan/node-agent`. За семь дней до истечения Node Agent сам
проверяет mTLS-сертификат, заменяет его и завершает процесс. Политика Compose
`restart: unless-stopped` запускает агент заново уже с новым сертификатом.

Для преднамеренной canary rollback rehearsal сервис может указать неуспешный
`health_url` кандидата и отдельный рабочий `rollback_health_url`. Параметры
`health_retries` и `health_delay_seconds` ограничивают время такой проверки;
обычный production release использует безопасные значения по умолчанию.

Приватный bundle для новой ноды генерируется без ручного копирования секретов:

```bash
.venv/bin/python nodes/ansible/bin/generate-node-bundle \
  --name nl-02 \
  --ip 192.0.2.20 \
  --domain neth2.example \
  --cdn-domain cdn-neth2.example \
  --acme-email operator@example \
  --output-dir /private/balagan/nl-02
```

Генератор создаёт inventory и `node.yml` с mode `0600`, уникальными panel
credentials, XHTTP path и локальным adapter token. Полная чистая установка
запускается одним wrapper-скриптом. Он передаёт исходники агентов в Ansible,
а Docker собирает образы непосредственно на ноде. Последовательность `01`–`07`
сначала выполняет enrollment Node Agent, затем запускает общий Compose-проект:

```bash
export BALAGAN_INVENTORY=/private/balagan/hosts.ini
export BALAGAN_VARS_FILE=/private/balagan/node.yml
export BALAGAN_VAULT_PASSWORD_FILE=/private/balagan/vault-password
read -rsp 'Core admin key: ' BALAGAN_CORE_ADMIN_KEY && export BALAGAN_CORE_ADMIN_KEY
nodes/ansible/bin/deploy-node clean
```

Если в vars нет готового enrollment token, wrapper запрашивает одноразовый token
у Core и передаёт его через временный файл `0600`. Admin key и token не попадают
в process arguments или Git. Перед запуском DNS основного и CDN-домена должен
указывать на новый IP, а SSH host key должен быть проверен оператором.

Для существующей legacy-ноды используется `deploy-node upgrade`: этот вариант
сначала переносит Xray с `443`, затем отдаёт порт сайту. Шаблон приватных
переменных находится в `inventory/node-vars.yml.example`. Секреты и production
inventory в Git не добавляются.

Подготовка без deployment:

```bash
python3.12 -m build nodes/vpn-agent
shasum -a 256 nodes/vpn-agent/dist/vpn_agent-*.whl
python3.12 -m pip install -r nodes/ansible/requirements-dev.txt
ANSIBLE_CONFIG=nodes/ansible/ansible.cfg \
  ansible-playbook --syntax-check nodes/ansible/playbooks/deploy-vpn-agents.yml
ANSIBLE_CONFIG=nodes/ansible/ansible.cfg \
  ansible-playbook --syntax-check nodes/ansible/playbooks/configure-xhttp-proxy.yml
ANSIBLE_CONFIG=nodes/ansible/ansible.cfg \
  ansible-playbook --syntax-check nodes/ansible/playbooks/deploy-node-agent.yml
ANSIBLE_CONFIG=nodes/ansible/ansible.cfg \
  ansible-playbook --syntax-check nodes/ansible/playbooks/update-node-components.yml
ANSIBLE_CONFIG=nodes/ansible/ansible.cfg \
  ansible-playbook -i localhost, nodes/ansible/playbooks/rehearse-node-update.yml
```

Перед реальным запуском нужны отдельное подтверждение, приватный inventory и
Vault secrets. Wrapper сам собирает и проверяет digest wheel-файлов.

# Node Ansible

Роль разворачивает несколько экземпляров legacy `vpn-agent` на уникальных
loopback ports и создаёт descriptors для единого Node Agent.

Безопасные свойства:

- SSH host key checking включён;
- artifact digest проверяется на controller до передачи;
- management API слушают только `127.0.0.1`;
- секрет находится в Ansible Vault и не записывается в обычные vars;
- rollout использует `serial: 1`, `max_fail_percentage: 0`;
- inbound создаются и обновляются идемпотентно через локальный x-ui API;
- каждый REALITY target до изменения inbound проверяется через `xray tls ping`
  на TLS 1.3 и через OpenSSL на ALPN `h2`;
- target с подтверждённым отказом полноценного REALITY handshake блокируется
  denylist даже тогда, когда обычные TLS/H2-проверки проходят;
- playbook не исполняет remote shell из Core.

Одна нода использует одно DNS-имя. Сайт занимает `443/tcp`, публичная панель
3x-ui — `2053/tcp`, XHTTP direct — `8443/tcp`, gRPC TLS — `9443/tcp`, VLESS
TCP+REALITY — `10443/tcp`. Внутренний HTTP x-ui доступен только на
`127.0.0.1:2054`; CDN-профиль выключен.

Из архива `vpn-ansible (1).zip` добавлена отдельная роль `xhttp_proxy` для
CDN/XHTTP reverse proxy. Она принимает только loopback upstreams, не содержит
production inventory и требует заранее выпущенный TLS-сертификат.

`node_agent` устанавливает pinned wheel, создаёт непривилегированную identity,
передаёт one-time enrollment token с mode `0600` и запускает enrollment только
при отсутствии `node-id`. Локальный token inbound adapters доступен обоим
процессам через отдельную read-only группу `balagan-node`.

`python_component_update` проверяет digest нового и last-known-good wheel,
сохраняет конфигурацию, обновляет один компонент, проверяет health и в `rescue`
восстанавливает wheel/config. Rollout playbooks всегда используют `serial: 1`.

Для преднамеренной canary rollback rehearsal сервис может указать неуспешный
`health_url` кандидата и отдельный рабочий `rollback_health_url`. Параметры
`health_retries` и `health_delay_seconds` ограничивают время такой проверки;
обычный production release использует безопасные значения по умолчанию.

Полная чистая установка запускается одним wrapper-скриптом. Он собирает оба
Python wheel во временную директорию, вычисляет SHA-256 и передаёт pinned
артефакты в последовательность `01`–`07`:

```bash
export BALAGAN_INVENTORY=/private/balagan/hosts.ini
export BALAGAN_VARS_FILE=/private/balagan/node.yml
export BALAGAN_VAULT_PASSWORD_FILE=/private/balagan/vault-password
nodes/ansible/bin/deploy-node clean
```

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

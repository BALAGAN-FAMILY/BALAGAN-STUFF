# Cloudcore: VPS для одной попытки ротации neth1

Модуль реализует инфраструктурную часть [ADR 0032](../../../docs/adr/0032-управляемая-ротация-neth1.md).
Одна попытка создаёт новую VPS, один Neutron port и отдельную security group.
Terraform не управляет DNS, действующей нодой, программами VPN и приватными
ключами. Bootstrap и cutover выполняет внешний runner.

## Контракт runner → Terraform

| Input | Тип | Назначение |
| --- | --- | --- |
| `attempt_id` | string | Уникальный неизменяемый slug/UUID попытки; используется в именах и metadata. |
| `image_id` | string | ID заранее проверенного образа Ubuntu 24.04. |
| `image_name` | string | Точное имя того же образа, по умолчанию `Ubuntu 24.04`. |
| `clone_image_id` | string/null | Private snapshot UUID, owner/project/source проверены worker; заменяет public image в clone-режиме. |
| `clone_flavor` | object/null | Фактические name/vcpus/ram/disk источника из Nova; обязателен для клона. |
| `flavor_id` | string | Для чистого bootstrap — hostvds-2; для клона — проверенный ID фактического тарифа источника. |
| `network_name` | string | Фактическое имя обнаруженной публичной сети; выбор по UUID. |
| `network_id` | string | ID выбранной сети из проверенного OpenStack mapping. |
| `subnet_id` | string | ID её IPv4 subnet. |
| `subnet_cidr` | string/null | Опциональный ожидаемый IPv4 CIDR subnet; по умолчанию читается из OpenStack. |
| `ssh_public_keys` | map(string) | Ровно четыре различных публичных ключа: `mirox`, `mirox-wsl`, `sanya-voron`, `core`. |
| `core_ssh_ipv4` | string | Фактический IPv4 Core; единственный SSH-источник `/32`. |
| `ssh_allowed_cidrs` | set(string) | Устаревший input: пустой либо ровно Core `/32`. |
| `xui_panel_port` | number/null | TCP-порт панели; по умолчанию `null`, правило отсутствует. |
| `xui_allowed_cidrs` | set(string) | IPv4 CIDR доступа к панели. `/0` разрешён только как явная настройка клонируемой панели; initial SG всё равно закрыта, worker открывает её после изоляции. |

`image_id`, `flavor_id`, `network_id`, `subnet_id` не имеют production defaults.
Runner получает актуальные значения через read-only OpenStack API и передаёт
JSON tfvars. Выбор следующей сети и учёт уже использованных сетей принадлежат
runner. Модуль повторно читает flavor, image, network и subnet: сверяет размер
flavor, имя/ID образа, имя/ID сети, принадлежность subnet и IP version. Образ
ищется по точному имени среди public images, без `most_recent`: неоднозначный
результат либо несовпадение ID останавливает plan.

При `clone_image_id != null` public image не запрашивается. Кандидат создаётся
с ingress SSH от Core и минимальным DHCPv4 (UDP67 broadcast/свой subnet, UDP68
из своего subnet), без прикладного egress, VPN и панели. После остановки скопированных
сервисов worker управляет временными правилами принадлежащей попытке SG через
Neutron. Для финального Nova rebuild Terraform сохраняет server/port/IP и игнорирует
изменение image_id; переход образов и ownership контролирует журнал worker.
Нельзя применять этот модуль для произвольных VM или запускать apply без worker.

## State и запуск

Каждой попытке нужны отдельные долговечные state и `TF_DATA_DIR` **вне Git**.
Например, runner создаёт каталог `/var/lib/balagan/rotation/<attempt_id>` с
правами `0700`, а файлы — `0600` (`umask 077`). State, JSON outputs и plan также
содержат служебные данные, хотя модуль не принимает секретов. State следует
резервировать и хранить на защищённом диске. Не используйте эфемерный `/tmp`
для состояния реальной попытки.

```sh
# Пример контракта; команды plan/apply здесь не выполнялись.
export TF_IN_AUTOMATION=1
export TF_INPUT=0
export TF_DATA_DIR="$ATTEMPT_DIR/.terraform"
terraform -chdir=infra/terraform/cloudcore init -input=false -lockfile=readonly \
  -backend-config="path=$ATTEMPT_DIR/terraform.tfstate"
terraform -chdir=infra/terraform/cloudcore plan -input=false -lock-timeout=60s \
  -var-file="$ATTEMPT_DIR/inputs.tfvars.json" -out="$ATTEMPT_DIR/attempt.tfplan"
# После разрешения runner применяет именно сохранённый plan:
terraform -chdir=infra/terraform/cloudcore apply -input=false "$ATTEMPT_DIR/attempt.tfplan"
terraform -chdir=infra/terraform/cloudcore output -json
```

`ATTEMPT_DIR` — абсолютный путь, созданный runner; `attempt_id` в tfvars должен
соответствовать этому каталогу. При resume, retry и destroy используются те же
inputs, backend path, `TF_DATA_DIR` и lock-файл провайдера. Не переиспользуйте
каталог/состояние для следующей попытки и не применяйте `-lock=false`.
Встроенный `terraform_data.attempt` фиксирует `attempt_id` и fingerprint inputs
при первом apply и блокирует план с другим ID или изменёнными inputs в уже
занятом состоянии. Он не заменяет правильный выбор backend и внешнюю
сериализацию операций. Runner проверяет JSON plan и не допускает замены VPS
при автоматическом retry: изменения кода модуля и внешнего состояния также
могут потребовать replacement. Удаление старой Cloudcore VPS
выполняется runner в её собственном state после retention; import действующих
ресурсов в state новой попытки не предусмотрен.

Если apply завершился неопределённо и ID кандидата отсутствует в state,
автоматически повторять создание нельзя. Runner сохраняет plan, inputs и state
и требует восстановления результата. Для диагностики есть metadata сервера
`rotation_attempt_id`, `balagan_node=neth1`, `managed_by=terraform`; имя сервера
`neth1-<attempt_id>`, порта `neth1-<attempt_id>-ipv4`, группы
`neth1-<attempt_id>-sg`. Description порта и группы содержит attempt_id.
Одного совпадения имени недостаточно для удаления. Cleanup выполняет destroy
всего проверенного состояния попытки, без `-target`, после проверки ID кандидата.

OpenStack provider получает credentials только из окружения worker: `OS_AUTH_URL`,
`OS_REGION_NAME`, `OS_AUTH_TYPE` и соответствующие `OS_*` для application credentials
либо password/project/domain auth. Не передавайте их как Terraform variables.
Cloudflare token, Ansible Vault и SSH private keys остаются у runner/Ansible.
Четыре keypair уже существуют в OpenStack; модуль не создаёт/не изменяет их и
не скачивает private keys. Nova поддерживает один `key_pair`, поэтому все четыре
публичных ключа runner передаёт через cloud-init, а не через поле Nova.

## Сеть, доступ и cloud-init

Cloudcore запрещает tenant задавать `fixed_ips`, `fixed_ips.subnet_id` и
`port_security_enabled` при создании порта в shared Internet-сети. Поэтому
модуль передаёт только проверенный network ID и получает адреса автоматически.
Security policy сети сохраняет настройки port security; модуль её не изменяет.
VPS подключается только через этот один порт; автоматического выбора NIC нет.
На порту явно назначена выделенная security group, её default rules удалены. Входящие
правила: TCP 80/443 и UDP 443 публично; TCP 22 только с `core_ssh_ipv4/32`; панель
только на `xui_panel_port` из `xui_allowed_cidrs`. Исходящий IPv4 разрешён для
VPN и node-initiated WSS; правил IPv6 нет. Neutron может автоматически назначить
IPv6; postcondition допускает его, но требует ровно один IPv4 в CIDR проверенной
IPv4 subnet. Guest IPv6 отключается через sysctl. Terraform outputs и inventory
содержат только выбранный IPv4. DNS/AAAA не создаются.

Cloud-init сохраняет стандартного Ubuntu-пользователя и добавляет четыре
ключа root с `disable_root: false`, `PermitRootLogin prohibit-password`,
`PasswordAuthentication no`, `KbdInteractiveAuthentication no`. Приватные ключи,
пароли, VPN credentials и скрипты установки в user-data отсутствуют. Runner
ждёт `cloud-init status --wait`, проверяет SSH и отсутствие глобального IPv6,
перед тем как передавать VPS в Ansible.
Для Ubuntu 24.04 с socket activation cloud-init сначала создаёт `/run/sshd`
с правами `0755`, затем запускает `sshd -t` и `systemctl reload-or-restart ssh`:
это работает и до первого SSH-подключения, когда `ssh.service` ещё не активен.

## Выходы Terraform → runner

`terraform output -json` возвращает обычные Terraform envelopes `{value,type,sensitive}`.
Runner извлекает `.instance_id.value`, `.public_ipv4.value`, `.inventory.value`.
Дополнительно доступны `attempt_id`, `port_id`, `network_name`.
`public_ipv4` берётся из единственного фактического IPv4 Neutron port;
не из DNS и не из неоднозначного `access_ip_v4`. Отсутствие IPv4, несколько IPv4
или адрес вне проверенного CIDR останавливают apply. Наличие автоматически
назначенного IPv6 не мешает выбору IPv4. Публичная маршрутизация выбранной Internet-сети
и доступность адреса проверяются runner до cutover.

`inventory` — объект Ansible JSON inventory, который можно сериализовать в
`inventory.json` внутри каталога попытки:

```json
{"all":{"children":{"rotation_candidate":{"hosts":{"neth1":{"ansible_host":"<public_ipv4>","ansible_user":"root","ansible_port":22,"rotation_attempt_id":"<attempt_id>","cloudcore_instance_id":"<instance_id>"}}}}}}
```

Inventory не содержит `ansible_ssh_private_key_file`, отключения host key
checking и секретов. Runner задаёт доступ к ssh-agent/ключу отдельно и проверяет
новый host key для нового адреса; readiness и cutover не являются Terraform outputs.

## Локальные проверки без облака

Terraform `>= 1.9.0, < 2.0.0`; OpenStack provider закреплён на `3.4.0`.
`.terraform.lock.hcl` следует хранить в Git. Для проверки нужны только Интернет
для установки провайдера и Terraform; реальные `OS_*` не требуются.

```sh
terraform -chdir=infra/terraform/cloudcore init -backend=false -input=false -lockfile=readonly
terraform -chdir=infra/terraform/cloudcore fmt -check -recursive
terraform -chdir=infra/terraform/cloudcore validate
terraform -chdir=infra/terraform/cloudcore test
```

Все `.tftest.hcl` используют `mock_provider "openstack"`: даже test run с
`command = apply` создаёт только объекты в памяти, не вызывает OpenStack API.
Проверки охватывают сеть/IPv4, размер VPS, public keys/root SSH, firewall,
inventory, ошибочные inputs/mapping и запрет смены attempt_id в одном state.

Проверено на Terraform 1.9.8: `fmt -check -recursive`, `validate`, 29 mock runs.
Сценарии включают dual-stack port с IPv6 первым в ответе, неверный/отсутствующий
IPv4, несовпадение subnet CIDR и bootstrap socket-activated SSH. Cloudcore policy
учтена по результатам отдельной проверки disposable VPS родительским runner;
сам модуль test вызывает только mock provider.

Lock-файл получен командой `terraform providers lock` для `windows_amd64`,
`linux_amd64`, `linux_arm64`. В окружении проверки Terraform Registry discovery
был недоступен, поэтому использован filesystem mirror официальных GitHub release
архивов OpenStack 3.4.0. SHA256 каждого архива сверен с опубликованным release
`SHA256SUMS`; lock содержит вычисленные Terraform `h1` этих трёх платформ.
Mirror/CLI config находятся вне репозитория и не нужны для обычной установки
через Registry. При недоступном Registry runner может задать `TF_CLI_CONFIG_FILE`
с `provider_installation.filesystem_mirror` на заранее проверенные архивы и
повторить `init -lockfile=readonly`.

Первичные источники:
[instance](https://registry.terraform.io/providers/terraform-provider-openstack/openstack/3.4.0/docs/resources/compute_instance_v2),
[port](https://registry.terraform.io/providers/terraform-provider-openstack/openstack/3.4.0/docs/resources/networking_port_v2),
[flavor](https://registry.terraform.io/providers/terraform-provider-openstack/openstack/3.4.0/docs/data-sources/compute_flavor_v2),
[subnet](https://registry.terraform.io/providers/terraform-provider-openstack/openstack/3.4.0/docs/data-sources/networking_subnet_v2),
[mock tests](https://developer.hashicorp.com/terraform/language/tests/mocking).

Выбор сети выполняет worker через актуальный Neutron inventory (ADR 0033).
Terraform выбирает network по UUID, фильтрует external/ACTIVE и сверяет имя и
подсеть. Названия Internet-08, Internet-19 и Unlisted-Internet-08 разрешены.
Для существующей попытки используются исходные tfvars и копия модуля.

Новые VPS доступны по SSH только через Core (ADR 0035). Worker работает на Core;
оператор использует `ssh -J root@CORE_IPV4 root@CANDIDATE_IPV4`. Ключи остаются
на машине оператора, agent forwarding не нужен. Tailscale не устанавливается.
Дополнительные SSH CIDR отклоняются; IPv6 не открывает обходной SSH-путь.

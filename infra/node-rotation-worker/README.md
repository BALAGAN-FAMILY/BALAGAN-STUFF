# Отдельный worker ротации

[Порядок действий оператора](../../docs/node-rotation.md) · [Проверка релиза](../../docs/deployment.md) · [Клонирование диска](../../docs/adr/0038-openstack-disk-clone.md)

Режим операции фиксируется при её создании. Для `terraform.disk_clone` нужны
приватные образы Glance, возможность rebuild и два окна остановки источника.
При восстановлении ориентируйтесь на сохранённую операцию и фактических владельцев ресурсов.

Для переноса без SSH к источнику доступен opt-in `terraform.disk_clone: true`:
см. [копирование диска](../../docs/node-rotation.md). Нужны Nova stop/start,
createImage/rebuild, Glance private images и Neutron SG API. Источник должен быть
Cloudcore VPS с локальным root disk, без Cinder/дополнительных дисков, и сохранённым
state предыдущей операции. Клон наследует фактический тариф источника. Менять
этот параметр для уже начатой операции бесполезно: режим зафиксирован в её journal.
Клонированные OS, x-ui и Xray не переустанавливаются; final capture сверяет их
хеши с сохранённым образом. Snapshot-режим останавливает источник до approve для
первого снимка и снова после approve для финального; остальные разделы ниже
описывают прежний SSH-режим. После cutover клонируемый источник остаётся выключен,
drain/DNAT на старом госте не выполняется. Его исходный IP больше не обслуживает
панель, но доменные URL панели и клиентских подписок сохраняются.

Образ собирается из корня репозитория: `docker build -f
infra/node-rotation-worker/Dockerfile .`. Entrypoint —
`python -m control_plane.rotation_runtime --manifest /run/rotation/manifest.yml`.
`--once` выполняет один проход очереди. PostgreSQL обязателен: advisory lock
на отдельном autocommit-соединении сериализует операции logical node, пока
короткие сервисные транзакции фиксируют этапы. Core API не запускает этот runner.
Уведомления получает бот из durable outbox; worker Telegram не вызывает.

`manifest.example.yml` — полный пример bootstrap. Заполнить verified image,
flavor IDs, четыре публичных SSH-ключа и **фактические** три Core
instance IDs из source descriptors. Только manifest задаёт SSH hosts, контейнеры,
playbooks и cloud inputs; вход API не содержит исполняемых параметров.
Private SSH key, manifest и environment-файл
хранятся вне Git, directory0700/files0600. Подписка bootstrap размещена на
кандидате. Временный Node Agent подключается к действующему Core с отдельной
identity rotation_test, исключённой из настоящих подписок. До выдачи ссылки
обязательны capabilities двух тестовых адаптеров и успешный node.probe через
mTLS WSS/outbox. Нужен публичный core-ca.crt в приватной конфигурации worker;
приватный CA-ключ worker не получает. enrollment_token вручную не задаётся.

Environment-файл содержит `OS_AUTH_URL` (явный Keystone v3: `/identity/v3`),
`OS_USERNAME`, `OS_PASSWORD`, `OS_PROJECT_ID`, домены пользователя/проекта и
region согласно OpenStack openrc; поддерживаются обычные переменные provider.
`/identity` автоматически нормализуется в `/identity/v3`, чтобы discovery не
переключал соединение на внутренний hostname Keystone. `CLOUDFLARE_API_TOKEN` —
account token, проверяется `/accounts/{account_id}/tokens/verify`.
Для локального verified mirror можно установить `TF_CLI_CONFIG_FILE`; production
использует обычный registry. Секреты не попадают в tfvars, логи ошибок или audit.

`compose.yml` — самостоятельный overlay с отключённым по умолчанию профилем
`rotation`. Задать переменные `BALAGAN_ROTATION_{CONFIG_DIR,STATE_DIR,ENV_FILE}`,
образ `BALAGAN_ROTATION_WORKER_IMAGE`, database URL, Fernet key и
`BALAGAN_CORE_PUBLIC_URL`. Последний обязан совпадать
с production_core_url и rotation_test.core_url в manifest. Запускать явно
`docker compose -f infra/node-rotation-worker/compose.yml --profile rotation up -d`.
Контейнер имеет privileged SSH credentials, локальный privileged mode и Docker
socket ему не нужны. Base deployment этот overlay автоматически не включает.

Каждая operation UUID имеет неизменяемые tfvars, копию модуля/provider lock,
отдельные Terraform state/TF_DATA_DIR, журнал и Ansible artifacts на persistent
volume. Журнал записывается атомарно с fsync до действий с неоднозначным исходом.
Replacement запрещён. Если apply оборвался до сохранения instance ID, worker
оставляет ресурс и сообщает `APPLY_OUTCOME_UNCERTAIN_RETAINED`; повторный create
не запускается. Для recovery оператор импортирует **точный** ресурс этой попытки
в её state после проверки metadata `rotation_attempt_id`; нельзя удалять каталог
и запускать новую попытку. Cleanup удаляет только проверенный state, не `-target`.

До approve source не изменяется. После approve Core останавливает новый fanout,
дожидается terminal commands и фиксирует dispatch fence. Worker запрещает restart
source Node Agent, останавливает его и x-ui, снимает финальный snapshot и запускает
candidate с прежней identity/journal. Core service отключает исключённые inbound
и снимает публикацию configs, сохраняя записи, затем проверяет свежие capabilities,
connection, все assignments/readback. Только после этого DNS A DNS-only меняется
с per-operation comment и проверкой исходного/конечного record. Cloudflare DNS
не гарантирует atomic HTTP CAS: advisory lock сериализует собственных writers;
чужие изменения выявляются compare/readback и требуют recovery.

Остановка x-ui может прервать активные TCP/VPN-соединения. После cutover source
x-ui запускается снова, source Node Agent остаётся остановленным. Входящие
соединения на старый panel port2053 перенаправляются iptables DNAT/MASQUERADE на
candidate, сохраняя старый URL в drain. Для других схем публикации панели нужны
соответствующие фиксированные правила перед production approval. Долгие SSH/
capture/bootstrap действия могут увеличить паузу сверх30 секунд. При rollback
worker останавливает candidate Node Agent, убирает свои NAT rules и восстанавливает
source x-ui/Node Agent и исходную restart policy. Ручное одновременное включение
обоих агентов с одной identity недопустимо.

После DNS switch countdown всегда3 часа. Тестовые ресурсы убираются отдельно;
ошибка cleanup оставляет stage failed/active slot и ресурсы для recovery через
бота. Первая source VPS другого провайдера имеет retirement_mode=manual.
Managed retirement требует ID предыдущей операции и её exact Terraform state;
удаление candidate текущей операции в retirement запрещено.


Worker автоматически выпускает сертификат для случайного test hostname через
Certbot DNS-01 Cloudflare. В manifest обязательны acme.email и token_env; токен
должен иметь Zone:DNS:Edit для тестовой зоны. Плагин создаёт и убирает TXT
challenge: https://certbot-dns-cloudflare.readthedocs.io/en/stable/.
ACME config/work/logs и lineage хранятся в приватном каталоге операции на
persistent volume; credential INI удаляется даже при ошибке. Certbot, плагин и
acme закреплены на 4.2.0, совместимой с Core cryptography>=44,<47. Сертификат
проверяется по SAN, сроку действия и соответствию ключу; его пути передаются
Ansible автоматически, статические certificate/private_key в manifest не нужны.

До bootstrap worker ждёт успешную SSH-аутентификацию candidate на порту22.
После bootstrap проверяет публичную HTTPS-подписку с обычной проверкой TLS,
без redirect/proxy из environment: нужны HTTP200 и base64 bundle двух VLESS URI.
Только после проверки операция переходит в awaiting_test. Ошибка оставляет
ресурсы и active slot для явного recovery. Тесты используют fake команды/HTTP;
выпуск настоящего сертификата и облачные действия при тестах не выполняются.

active-sources хранит точный server_id, previous_operation_id, SSH port22 и
container нового source; исходный snapshot операции неизменяем. Cleanup после
rollback восстанавливает registry и не перезаписывает чужую активную операцию.
Retirement сверяет previous journal и текущий registry; после начала destroy
старого source rollback запрещён, чтобы не переключить DNS на удалённый сервер.


Перед freeze обязателен public_aliases: полный список destination/server имён
из source native links, включая альтернативное имя, если его использует external
proxy. SNI без server destination не заменяет инвентаризацию. Через OS resolver
проверяются все цепочки CNAME до dns_name (не более8 переходов), затем A dns_name
должен совпасть с текущим source IP. Worker не меняет DNS чужой зоны. Первую
настройку REG.RU оператор выполняет отдельно; ошибка preflight оставляет source
запущенным. Переходы ожидания quiesce/capabilities/readback ограничены15 минутами;
таймаут сохраняет failed и active slot для recovery.

POST /api/v1/family/node-rotations/{id}/recover с confirmed=true доступен только
rotation administrators. До switch он переводит failed→cleanup, после —
failed→rolling_back. История и исходная попытка сохраняются; ошибки cleanup
оставляют ресурсы/slot в failed, retry разрешён только после завершённого cleanup.

Cleanup удаляет controller bootstrap.json, vars.json и приватный ACME-каталог
тестовой попытки. Production capture и Terraform journal/state сохраняются для
rollback/recovery. Снимок Core entitlements при approve учитывает generation,
status, access_tier и expires_at. Для неизменившихся assignments миграция выдаёт
client_configs.get вместо upsert; новые и изменившиеся desired состояния получают
мутации. Rollback аннулирует также readback-команды этой операции, восстанавливает
status/runtime_status source и оставляет candidate-only inbound offline.

Rehearsal: tests/e2e/rotation_worker_rehearsal.py --manifest PRIVATE_MANIFEST
--mode prepare создаёт queued в пустой PostgreSQL rotation_rehearsal. Затем
worker --once дважды, helper --mode reject, worker --once, helper --mode verify.
URL БД и synthetic Fernet key передаются через worker environment. Verify проверяет
rejected, освобождённый slot, destroyed state, удаление DNS и test secrets.

Отдельный платный disk-clone rehearsal:
`python tests/e2e/rotation_disk_clone_rehearsal.py --manifest PRIVATE_MANIFEST
--state-root NEW_EMPTY_PRIVATE_DIRECTORY --protected-server PRODUCTION_SERVER_UUID
--source-flavor VERIFIED_FLAVOR_UUID --network VERIFIED_NETWORK_NAME`.
Запускать в ограниченном контейнере на Core с read-only cloud credentials и
новым пустым state directory. Он создаёт только две disposable VPS с искусственными
клиентами/сертификатом, проверяет private snapshot, DHCP/SSH при закрытом WSS,
полную копию файлов, финальный rebuild с поздними изменениями и rollback.
Production server используется только для GET/сравнения состояния. В `finally`
удаляются обе VPS и образы строго по journal/state; результат — private drill.json.
Нельзя удалять state при неполной очистке: он нужен для адресного recovery.

По умолчанию terraform.network_discovery=all_public: networks/subnets читаются
из OpenStack API для OS_REGION_NAME и OS_INTERFACE (по умолчанию public).
Используются password/v3password либо v3applicationcredential, стандартные OS_*
и проверка TLS (OS_CACERT поддержан, OS_INSECURE запрещён). Ручной networks mapping
не ограничивает этот режим. Для rehearsal явно задать network_discovery: static
и networks mapping. В all_public подходят ACTIVE external сети с одной
публичной IPv4 subnet и allocation pool, независимо от имени. UUID и CIDR
выбранной сети сохраняются до Terraform apply.

Для bootstrap требуется ansible.vars.rotation_test.egress_balancer_tag.
До аренды worker снимает фиксированный read-only экспорт выбранных transit
outbounds и зависимостей через source SSH. JSON содержит transit credentials,
хранится в test-egress.json с правами0600 вне Git и удаляется при cleanup.
Bootstrap копирует его на кандидата, заменяет direct fallback на blackhole и
исключает WireGuard (общий peer нельзя одновременно запускать на двух VPS).
Полный production snapshot и исходная маршрутизация не меняются до approve.
Выдача preview требует test-vpn-check.json с успешными HTTPS/exit-IPv4
проверками обоих native self-steal URI. Это отдельный gate от mTLS WSS.

Worker для новых VPS запускается только на Core. В inputs обязателен
core_ssh_ipv4 (фактический глобальный IPv4 Core, не адрес Cloudflare). Перед
арендой он проверяется, SSH ingress вычисляется как ровно Core/32. Оператор
подключается `ssh -J root@CORE_IPV4 root@CANDIDATE_IPV4`; свои приватные ключи
на Core копировать не нужно. При недоступном Core остаётся консоль OpenStack.

Для приватных образов задать ansible.vars.rotation_registry_config_file —
приватный Docker config.json только с read-only GHCR credentials. Ansible
передаёт его через SSH в отдельный каталог 0700, скачивает точный digest и
удаляет каталог в always, включая ошибку pull. Токен не попадает в argv или
логи. Рабочий /root/.docker/config.json кандидата не изменяется.

На Core файл конфигурации registry должен иметь права 0600 и быть доступен
worker только через приватный read-only mount /run/rotation. Копировать
следует только credentials ghcr.io, без доступов к другим registry.

## Обновление из GHCR

`deploy-core-release.yml` обновляет уже установленный `node_rotation_worker`
после проверки публичного API и запуска ботов. В манифесте обязательны девять
образов. Роль читает из меток контейнера пути к `docker-compose.json` и
`rotation.override.json` проекта `balagan-live`. Сохраните исходные файлы и
приватные каталоги конфигурации, на которые они ссылаются. Для первой установки
используйте инструкцию выше. При отсутствии установленного worker или его
override роль остановится до изменения приложений.

В каталог релиза попадает копия override с прежними настройками Core,
Family-бота и worker. Относительные пути к env-файлам и каталогам привязаны
к каталогу прежнего базового Compose. Все три образа закреплены по digest из нового манифеста.
Для следующего запуска укажите оба файла нового релиза в
`core_release_current_compose_files`. Worker пересоздаётся без ожидания окончания
замены VPS. Оператор сам выбирает время выкладки. При ошибке после попытки
обновить worker Ansible пытается вернуть его из предыдущих файлов Compose.
Откат контейнеров не отменяет уже выполненные операции в облаке.

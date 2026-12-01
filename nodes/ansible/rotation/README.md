# Ротация neth1: контракт runner → Ansible

Этот каталог реализует согласованный ADR 0032 и сохраняет фактическую конфигурацию,
а не запускает общий `site.yml`. Playbook не меняет DNS, Core и исходный сервер.
Рабочая ОС кандидата — Ubuntu 24.04 amd64, VPS `hostvds-2`.

Рабочий controller запускается на Core с Linux/Ansible/SSH.
Оператор подключается к новой VPS через `ssh -J root@CORE_IPV4 root@CANDIDATE_IPV4`. Inventory содержит ровно
по одному узлу в группах `rotation_candidate` и `rotation_source`. Все private
vars и результаты находятся **вне Git**, каталоги controller должны быть 0700.

```sh
cd nodes/ansible/rotation
ansible-playbook -i /private/hosts.ini bootstrap.yml -e @/private/rotation.yml
# После проверки телефона, одобрения и остановки source node_agent родителем:
ansible-playbook -i /private/hosts.ini capture.yml -e @/private/rotation.yml
ansible-playbook -i /private/hosts.ini promote.yml -e @/private/rotation.yml
```

`bootstrap` устанавливает pinned x-ui/Xray, Nginx stream, Docker, два тестовых
VLESS inbound, два loopback vpn-agent и один Node Agent с временной identity **действующего** Core.
Тестовые UUID, panel identity, REALITY keys и token генерируются на кандидате;
повторный запуск использует тот же state. TLS для случайного тестового hostname
выдаёт runner до запуска. Одноразовую подписку runner получает из native API
двух агентов (`GET /users/<uuid>/config` с локальным bearer token). Файл
`/opt/balagan/rotation/<id>/test-state.json` содержит UUID и REALITY public key.
Bootstrap не читает production клиентов и Node Agent identity; worker заранее
экспортирует только выбранные Helsinki outbounds в приватный egress_file.

Для самостоятельного loopback Core rehearsal требуется явный
`rotation_isolated_rehearsal=true` (только https://rotation-core.invalid:18443).
Штатный worker принудительно отключает этот флаг и требует тестовую identity.
Для Core rehearsal конфиг Node Agent расположен в `test/node/config.yml`,
state — в `test/state`, trust anchor — в `test/state/identity/ca.crt`, token —
в `test/state/enrollment.token` относительно рабочего каталога попытки.
Токен Core должен быть привязан к имени `rotation-test-<rotation_id>`;
токен на другое имя будет отклонён Core с `409`. При promotion enroll
не выполняется: используются source identity и journal.
После `rotation_core_rehearsal.py prepare` передайте CA с controller через
`rotation_test.ca_certificate`, token через `rotation_test.enrollment_token`
и повторите bootstrap. При наличии `test/database-ready` он сохраняет БД,
panel credentials, UUID и добавленных клиентов. Nginx подключает `conf.d`,
поэтому ingress helper на loopback `18443` переживает повторный bootstrap.
До promotion оба тестовых inbound используют выбранный Helsinki egress.
Прямой fallback заменён blackhole. WireGuard peer не клонируется, чтобы
не нарушить endpoint действующего source; остаются прокси-выходы, допускающие параллельные подключения.
После bootstrap vpn_probe.py запускает matching Xray-клиент для каждого native
URI, выполняет HTTPS и сверяет внешний IPv4, отличный от IP кандидата.
Без обоих успешных результатов worker не выдаёт ссылку в бота.

`capture` исполняет Python по SSH stdin без upload, remote tmp, остановки служб
или записи на source. SQLite открывается `mode=ro`, backup выполняется в память;
включает WAL-данные. Условие handoff — source Node Agent остановлен и остаётся
остановленным до завершения/отмены переноса. Runner обеспечивает fencing команд
Core; source Xray продолжает обслуживать клиентов. Одновременные записи через
панель после snapshot в перенос не попадут: runner согласует окно финального
снимка. Архив на controller: `<rotation_artifact_dir>/<rotation_id>/capture.tar.gz`
и отдельный `capture.tar.gz.sha256`. Права 0600. Все имена файлов, symlink targets,
содержимое и SQLite semantic hashes проверяются до импорта. В архив входят все
таблицы x-ui, settings, users, api_tokens, normalized clients/client_inbounds,
legacy settings.clients, сертификаты, сайт, весь Nginx, agent configs, identity
и согласованный backup journal. Вывод команд не содержит секретов.

`promote` сначала проверяет архив/версии/три ID, затем останавливает только
candidate compose и x-ui/Nginx. Сохраняет test state и существующую candidate БД
в immutable `before-promote/`. Восстанавливает полный source DB и архивированные
файлы, меняет **только `inbounds.enable`** для остальных профилей; ничего не
удаляет. `activation.json` перечисляет исходную и новую активацию каждого
inbound. Проверка сравнивает каждую строку всех таблиц и schema, включая
побайтовые JSON settings/credentials; исключение — только эта колонка.
Настройки панели, пароли, UUID, manual/disabled/expired clients, Helsinki egress,
externalProxy, SNI neth2/neth1 сохраняются. Запускаются три выбранных адаптера
и один Node Agent с source identity/journal, без enroll. После запуска runner
проверяет Core/публичный VPN и только затем делает DNS cutover. Повторный promote
с тем же snapshot не откатывает journal и клиентские изменения после первого
старта. Новый rotation_id обязателен для новой попытки. При сбое после остановки
candidate остаётся остановленным: parent получает ненулевой exit code, source
data plane продолжает работать. Source Node Agent нельзя включать параллельно.

Production runtime использует стабильные host paths: `/etc/vpn-agents`,
`/opt/xui_api_config.json`, `/etc/balagan/node-agent` и
`/var/lib/balagan/node-agent`. Compose сохраняется одновременно в рабочий каталог
попытки и `/opt/balagan/node/docker-compose.yml`; оба файла описывают те же
канонические mounts. Каталог `production/` попытки служит staging, контейнеры
его не читают. Поэтому следующий capture с `defaults.yml` снимает фактически
используемые и обновлённые файлы, без зависимости от ID предыдущей попытки.
Маркер импорта по-прежнему запрещает replay старого snapshot после активации.

Обязательные private vars (полный пример — `vars.example.yml`):

- `rotation_id`: стабильный ID попытки `[A-Za-z0-9_-]+`.
- `rotation_candidate_address`: ровно `ansible_host` кандидата, отличен от source.
- `rotation_artifact_dir`: абсолютный каталог на controller.
- `rotation_xui_release`: `version`, официальный GitHub `url`, `sha256` (64 hex).
- `rotation_xray_release`: аналогично; обе версии совпадают со snapshot source.
- `rotation_images.vpn_agent` и `.node_agent`: `ref` плюс либо pinned digest
  `registry/image@sha256:...`, либо `context_archive` + `context_sha256` для
  существующих Dockerfile `nodes/vpn-agent` и `nodes/node-agent`. Context tar
  содержит Dockerfile в корне; controller готовит их заранее.
- `rotation_test`: `hostname`, controller `certificate`/`private_key`,
  `core_url`, `ca_certificate`; одноразовый `enrollment_token` передаёт worker.
  Регистрация изолирована rotation_id и не получает production assignments.
- `rotation_profiles`: ровно три `{id, service, api_port}`: source CDN,
  self-steal Reality, self-steal XHTTP. При текущем source: 4/xhttp-cdn/9102,
  14/self-steal-reality/9111, 15/self-steal-xhttp/9112. Helper проверяет протокол,
  loopback ports 8003/24446/18879, local target 24447 и externalProxy.
- `rotation_source_node_container`: имя остановленного source node_agent.
  Capture проверяет `docker inspect`; используйте фактическое имя из source.
- `rotation_capture_ssh_args`: список дополнительных SSH аргументов controller
  (IdentityFile, ProxyJump и т.п.). Host key verification не отключается.

Стандартные capture paths перечислены в `defaults.yml`. Добавляйте внешние
cert/site/egress dependencies через `rotation_capture_extra_paths`, restore
через `rotation_restore_extra_paths`; отсутствие любого обязательного пути
считается ошибкой. Нельзя добавлять `/`, `/proc`, `/sys`, `/dev` или домашние SSH
ключи. Файл x-ui DB и journal снимаются SQLite backup, не raw copy.

Локальная проверка без серверов:

```sh
python -m pytest nodes/ansible/rotation/tests -q
ansible-playbook -i nodes/ansible/rotation/tests/inventory.ini nodes/ansible/rotation/bootstrap.yml --syntax-check
ansible-playbook -i nodes/ansible/rotation/tests/inventory.ini nodes/ansible/rotation/capture.yml --syntax-check
ansible-playbook -i nodes/ansible/rotation/tests/inventory.ini nodes/ansible/rotation/promote.yml --syntax-check
```

В rotation_test обязательны egress_balancer_tag (например Helsinki-most),
egress_file на controller, его SHA256 и candidate_ip. Worker создаёт их сам.
Helper egress.py читает source SQLite mode=ro через SSH stdin, без uploads,
остановки служб и изменений source. Тестовая политика строже production:
весь тестовый пользовательский трафик уходит в Helsinki, правил direct для .ru
нет. Source production config не меняется. После bootstrap worker обязательно
проверяет mTLS WSS и node.probe через действующий Core. Изолированный Core
rehearsal остаётся только самостоятельным инструментом разработки.

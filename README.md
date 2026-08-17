# vpn-full-setup

Полный цикл подготовки сервера под VPN на x-ui/Xray: от чистого Ubuntu
до работающего `vpn-agent`. Собрано из двух источников:

- ваш архив `prepare.zip` — подготовка Ubuntu, certbot, nginx, установка x-ui;
- `vpn-agent` + его Ansible-деплой, которые мы обсуждали раньше.

## Порядок выполнения

```
01-prepare-ubuntu.yml   пакеты, UFW, часовой пояс, ПОЛЬЗОВАТЕЛЬ vpn-agent
02-certbot.yml          сертификат Let's Encrypt (standalone)
03-nginx.yml            nginx + xhttp-реверс-прокси + "витринный" сайт
04-x-ui-install.yml     установка x-ui, SSL в БД x-ui, /opt/xui_api_config.json
        │
        ▼
05-vpn-agent.yml        находит/создаёт inbound в x-ui через API,
                        /etc/vpn-agents, systemd unit, запуск агента
```

Всё гоняется двумя командами:

```bash
ansible-playbook playbooks/site.yml            # 01→02→03→04
ansible-playbook playbooks/05-vpn-agent.yml --ask-vault-pass
```

Заходить в панель x-ui руками не нужно — 05-плейбук сам находит или
создаёт inbound через x-ui API (идемпотентно, по `remark == agent_id`
из `host_vars`), см. **"Автосоздание inbound"** ниже.

## Что где лежит

```
vpn-full-setup/
├── ansible.cfg
├── inventory/
│   ├── hosts.ini                        # ваш оригинал: группа vpn_nodes, host lamar
│   ├── group_vars/vpn_nodes/
│   │   ├── vars.yml                      # vpn_agent_backend_url (несекретно)
│   │   └── secrets.yml.example           # шаблон под vpn_agent_backend_token (→ vault)
│   └── host_vars/
│       └── lamar.yml                     # vpn_agents для конкретно этого сервера
└── playbooks/
    ├── site.yml                           # 01→02→03→04 одной командой
    ├── 01-prepare-ubuntu.yml
    ├── 02-certbot.yml
    ├── 03-nginx.yml
    ├── 04-x-ui-install.yml
    ├── 05-vpn-agent.yml
    ├── tasks/
    │   ├── agent.yml
    │   └── ensure_inbound.yml               # найти/создать inbound через x-ui API
    └── templates/
        ├── xhttp-method.conf.j2           # ваши, nginx
        ├── xhttp-origin.conf.j2           # ваши, nginx
        ├── config.yml.j2                  # мои, vpn-agent
        ├── inbound-vless.yml.j2
        ├── inbound-xhttp.yml.j2
        ├── inbound-cdn.yml.j2
        ├── inbound-grpc.yml.j2
        └── vpn-agent.service.j2
```

## Автосоздание inbound (отступление от буквы ТЗ, по вашей просьбе)

ТЗ (раздел 19) прямо говорит: "Ansible не создаёт inbound". Причина
разумная — создание inbound это разовая операция с протокол-специфичными
параметрами, обычно её делают руками один раз. Но по вашей просьбе я
это автоматизировал: `05-vpn-agent.yml` перед деплоем каждого агента
(`playbooks/tasks/ensure_inbound.yml`) сам обращается к x-ui API:

1. `GET /panel/api/inbounds/list` — ищет inbound с `remark == agent_id`.
2. Если нашёл — просто использует его `id`. Повторные прогоны ничего
   не пересоздают и не ломают (идемпотентно).
3. Если не нашёл — собирает `settings`/`streamSettings`/`sniffing` из
   `agent.inbound.*` (protocol/network/security/xhttp/grpc/reality) и
   создаёт через `POST /panel/api/inbounds/add`, затем повторно
   запрашивает список, чтобы узнать ID нового inbound'а.
4. Найденный/созданный `id` подставляется в `agent.inbound_id` — все
   остальные задачи (`config.yml`, `inbound.yml`, systemd unit)
   используют его как раньше, ничего в них менять не пришлось.

**Сам `vpn-agent` (Python-код) при этом не поменялся ни строчкой** —
он как не умел создавать inbound, так и не умеет (раздел 10/11 ТЗ в
коде не трогал). Все действия выше — подготовка на стороне Ansible,
до первого запуска агента. Если ID-резолвинг почему-то не сработает,
сработает защита из самого агента: он откажется стартовать с понятной
ошибкой "inbound не найден" (см. `cli.py`).

**Поддержаны 3 типа сети**: `tcp+reality`, `xhttp`, `grpc` — под них есть
готовые ветки в `ensure_inbound.yml`. Для `reality` дополнительно нужен
`private_key` в `host_vars` (не хранится больше нигде — не в
`inbound.yml` агента, не в клиентских ссылках, используется только этим
Ansible-запросом). Как получить — закомментированный пример в
`host_vars/lamar.yml`.

**Допущение, которое стоит свериться с вашей реальной панелью** (тот
же принцип, что я уже применял в `xui_client.py`): эндпоинты
`/panel/api/inbounds/list` и `/panel/api/inbounds/add`, а также схема
`streamSettings` для reality/xhttp/grpc соответствуют актуальной версии
mhsanaei/3x-ui (тот форк и ставит `04-x-ui-install.yml`). Если формат
отличается — правки нужны только в `ensure_inbound.yml`, остальной
проект не меняется.

## Что именно я поменял в ваших файлах (и почему)

1. **Баг в `04-x-ui-install.yml`**: в блоке `/opt/xui_api_config.json`
   использовалась переменная `{{ domain_name }}`, которая нигде не
   определена (в инвентаре есть только `domain`). При первом реальном
   запуске это упало бы с ошибкой "undefined variable". Заменил на
   `{{ domain }}`.
2. **`hosts: all` → `hosts: vpn_nodes`** в `04-x-ui-install.yml` — для
   единообразия с остальными плейбуками (по факту разницы нет, пока в
   инвентаре одна группа, но так безопаснее при добавлении новых хостов
   вне этой группы).
3. **Путь к шаблонам nginx**: было `../templates/...` (шаблоны лежали в
   отдельной папке `templates/` на уровне выше `playbooks/`). Перенёс
   `xhttp-method.conf.j2` и `xhttp-origin.conf.j2` в `playbooks/templates/`
   — теперь все шаблоны проекта (и ваши nginx, и мои vpn-agent) в одном
   месте, путь поправлен на `templates/...`. Логика и содержимое обоих
   файлов не тронуты.
4. **`local_api_url` в `04-x-ui-install.yml`**: было
   `http://127.0.0.1:{{ xui_port }}/{{ xui_basepath }}` — с уже вклеенным
   web_base_path. Но `web_base_path` там же записан ещё и отдельным
   полем, а `vpn-agent`'s `XUIClient` сам добавляет `web_base_path` к
   `local_api_url` при формировании URL (так и по ТЗ, раздел 2 — в
   примере JSON `local_api_url` дан БЕЗ пути). При старой версии путь
   бы задвоился, и все запросы агента к x-ui падали 404. Убрал
   `web_base_path` из `local_api_url`, оставил только
   `http://127.0.0.1:{{ xui_port }}`.
5. Больше никакой логики в 01-04 не менял — они делают то же самое, что
   делали в вашем архиве.

## Про "создание пользователя" и "доступность файлов"

- **Пользователь**: системный `vpn-agent` (без shell, `nologin`) теперь
  создаётся в самом первом плейбуке — `01-prepare-ubuntu.yml`, вместе с
  остальной базовой подготовкой сервера. Именно он потом владеет всем,
  что относится к vpn-agent.
- **Доступность файлов** — сведено по всей цепочке в одну модель прав:
  - `/etc/vpn-agents` — `root:vpn-agent`, `0750`
  - `/etc/vpn-agents/secrets/` — `vpn-agent:vpn-agent`, `0700`
  - `secrets/backend_token` — `vpn-agent:vpn-agent`, `0600`
  - `/etc/vpn-agents/<type>/{config,inbound}.yml` — `vpn-agent:vpn-agent`, `0640`
  - `/opt/xui_api_config.json` — `root:root`, `0600` (создаётся 04-плейбуком)
  - файлы сайта в `/var/www/acme/hinterland` — `www-data:www-data` (как в вашем оригинале)
  - systemd unit каждого агента ограничен `ReadWritePaths` только своей
    папкой `/etc/vpn-agents/<type>/` — агент физически не может писать
    за её пределы, даже если что-то в коде пойдёт не так.

## Секреты

```bash
cp inventory/group_vars/vpn_nodes/secrets.yml.example inventory/group_vars/vpn_nodes/secrets.yml
$EDITOR inventory/group_vars/vpn_nodes/secrets.yml
ansible-vault encrypt inventory/group_vars/vpn_nodes/secrets.yml
```

## Проверка

```bash
ansible-playbook playbooks/site.yml --syntax-check
ansible-playbook playbooks/05-vpn-agent.yml --syntax-check
```

Оба прогнаны при подготовке этого архива — синтаксис чист, шаблоны
`inbound-*.yml.j2` рендерятся в валидный YAML (проверено на примере
`host_vars/lamar.yml`, который уже согласован с вашим nginx-конфигом:
`type: cdn`, `listen 127.0.0.1:8003`, `path: /api-test` — те же значения,
что и в `xhttp-origin.conf.j2`).

## Важно перед первым реальным запуском

- `04-x-ui-install.yml` **пропускает установку целиком**, если на сервере
  уже стоит x-ui (`/usr/local/x-ui/x-ui` существует) — это защита от
  затирания текущих настроек, поведение из вашего оригинала, не менял.
  Если x-ui был установлен ДО этого плейбука каким-то другим способом,
  `/opt/xui_api_config.json` создан не будет — тогда его нужно будет
  завести руками, иначе `vpn-agent` не запустится (раздел 2 ТЗ).
- `ensure_inbound.yml` ищет/создаёт inbound по `remark`. Если вы **уже**
  создали нужный inbound вручную раньше (до перехода на автосоздание) —
  просто переименуйте его `remark` в панели на значение `agent_id` из
  `host_vars`, и 05-плейбук его найдёт и переиспользует, а не создаст
  дубликат.
- Если сеть/протокол агента не входит в три поддержанные (`tcp+reality`,
  `xhttp`, `grpc`) — плейбук остановится с понятной ошибкой на
  `assert`, не наделав частично неконсистентных inbound'ов.

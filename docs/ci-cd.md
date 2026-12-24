# GitHub Actions для BALAGAN

Решения описаны в [ADR 0020](adr/0020-github-actions-ci-release.md),
[ADR 0029](adr/0029-автоматическая-публикация-ghcr.md) и
[ADR 0030](adr/0030-управляемый-ghcr-release-core.md). Workflows живут в
`BALAGAN-FAMILY/BALAGAN-STUFF`; имя remote в локальной копии не меняет целевой
репозиторий GitHub Actions.

## CI

`ci.yml` запускается для PR в `main` и как обязательная проверка перед
публикацией образов. Он выполняет:

1. Тесты текущих Python-пакетов и архивных компонентов. Архивный Backend
   получает изолированный PostgreSQL 16. Пакет `contracts` — обязательная
   проверка: фикстуры используют числовые ID как текущий Core–Node protocol,
   а синтетические URI включают VLESS, Trojan и Hysteria2.
2. Core–Node E2E и тесты Ansible-шаблонов, не требующие реальных серверов.
3. Сборку Docker-образов Core, Billing, Telegram Bot, Node Agent, VPN Agent и
   PostgreSQL без отправки в registry.

Задания не получают production-секретов. Проверки Ansible используют тестовые
шаблоны, а не приватный inventory или Vault.

## Обязательное ревью Codex

`codex-review-gate.yml` публикует commit status `Codex Review Gate` для
текущего SHA открытого PR в `main`. Workflow запускается при появлении PR,
новых коммитах, переходе из draft и изменениях комментариев официального бота
Codex. Используется код из доверенной ветки, с правом записи только статусов
и правами чтения PR и комментариев.

Статус становится успешным только при завершённом code review текущего SHA
с подтверждённым отсутствием неустранённых замечаний. При замечаниях статус
отрицательный, при отсутствии актуального результата или неизвестном формате
сводки — pending. После исправления необходимо дождаться нового ревью.
Если автоматическое ревью не запустилось, авторизованный участник может
запросить его комментарием `@codex review`.
В текущих настройках Codex автоматическое ревью распространяется на PR
участников команды. Остальные PR также должны получить ревью для слияния.

В публичном репозитории действует [правило защиты main](https://github.com/BALAGAN-FAMILY/BALAGAN-STUFF/settings/rules/30352718).
Оно требует PR и успешного статуса `Codex Review Gate` от GitHub Actions.
Список исключений пуст. Число обязательных одобрений от людей равно нулю.
Тесты и сборка CI запускаются отдельно. Единственный обязательный статус
в этом правиле — `Codex Review Gate`.

В разделе Checks откройте `Codex Review Gate` и сравните SHA последнего коммита
со сводкой `Codex Review Summary` в обсуждении PR.

| Статус | Действия автора |
|---|---|
| `pending` | Переведите черновик в Ready for review. Дождитесь результата для текущего SHA. Если ревью пропущено, запросите его через `@codex review`. |
| `failure` | Исправьте замечания, отправьте изменения в ветку PR и дождитесь повторного ревью. Проверка читает признак открытых замечаний из сводки Codex. |
| `success` | Codex завершил ревью текущего SHA без открытых замечаний. Перед слиянием проверьте также результат CI. |

Если сводка обновилась, а статус отстаёт, откройте **Actions → Codex review gate
→ Run workflow**, выберите `main` и укажите номер PR в `pr_number`. Этот запуск
перечитает сводку через GitHub API. Для повторного анализа кода используйте
комментарий `@codex review`.

Интеграция зависит от формата машинной сводки `codex-review-state:v1`,
публикуемой официальным ботом Codex. Если формат изменится, слияние останется
заблокированным до обновления интеграции.

## Публикация в GHCR после push в main

Каждый push в `main` запускает `Publish images`. Workflow полностью выполняет
тот же CI, затем отправляет образы в GHCR с тегами `sha-<полный SHA>` и `main`.
Отдельно публикуется `balagan-restore-drill`: он не входит в manifest Core,
поскольку запускается systemd timer'ом на backup receiver, но Ansible принимает
его только по immutable digest.
После этого он публикует OCI-образ `balagan-core-release-manifest`: в нём лежит
JSON со всеми точными ссылками `repository@sha256:...` для этого коммита.

Для production используется только manifest и его digest. Тег `main` удобен
для просмотра, но не используется при деплое.

Нужны разрешённые GitHub Actions и право публикации packages для репозитория.
Workflow использует `GITHUB_TOKEN`; персональный токен и SSH-доступ к серверам
не нужны. Если организация ограничивает Actions, нужно разрешить две
закреплённые версии `actions/checkout` и `actions/setup-python`.

Выпуск **не меняет работающие серверы**. Для обычного application release
оператор передаёт digest manifest и read-only `read:packages` credential в
приватный Vault-файл, затем запускает `deploy-core-release.yml`. Playbook
извлекает manifest, создаёт backup, проверяет Compose bundle и обновляет Core,
Billing и ботов с health checks и rollback. PostgreSQL, Nginx, сети, volumes,
on-host secrets и миграции не входят в этот путь. Они требуют отдельного,
явно согласованного rollout.

## Локальная проверка

Тесты каждого пакета запускаются из корня репозитория после установки его
dev-зависимостей, например:

```bash
python3.12 -m pip install -e './core/control-plane[dev]'
python3.12 -m pytest core/control-plane/tests
```

Для связанного набора дополнительно установите Node Agent, VPN Agent,
`nodes/ansible/requirements-dev.txt` и выполните:

```bash
python3.12 -m pytest tests/e2e nodes/ansible/tests
```

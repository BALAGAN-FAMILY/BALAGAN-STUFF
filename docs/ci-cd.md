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
2. Ruff, Core–Node E2E, тесты шаблонов Ansible и ротации, проверка синтаксиса обновления ноды.
3. В `infra/terraform/cloudcore` выполняются `init -backend=false`, `fmt -check -recursive`, `validate` и `test` с имитацией облачного API.
4. Сборку девяти образов без отправки в registry. В матрицу входят Core, Billing, оба бота, оба агента, PostgreSQL, worker ротации и проверка восстановления.

Задания не получают production-секретов. Проверки Ansible используют тестовые
шаблоны, а не приватный inventory или Vault.

Три задания PostgreSQL выполняются параллельно. Для публикации должны пройти все три.

| Задание | Что проверяет |
|---|---|
| `migrations and restricted roles` | Миграции, права ролей, ротацию нод и миграцию владельца Family на сервисе PostgreSQL 16. Кеш pip зависит от обоих `pyproject.toml` Core и Billing. |
| `crash recovery` | `restart_drill.py` аварийно останавливает PostgreSQL и проверяет автоматический перезапуск и сохранность записи. |
| `Core and Billing recovery` | `application_recovery_drill.py` проверяет API после отключения БД, аварии и старта приложений раньше БД. |

Оба сценария восстановления используют собственные одноразовые контейнеры и тома.
Для локального запуска используйте изолированный Docker-хост без рабочих томов.
[Инструкции восстановления](postgres-recovery.md)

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

В списке проверок PR откройте `Codex Review Gate` и сравните SHA последнего коммита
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

## Кеш Docker-сборок

У каждого из девяти образов матрицы свой раздел кеша GitHub Actions (`type=gha`,
API v2, `scope=balagan-<имя>`). В PR BuildKit читает доступный кеш основной ветки.
При проверке `main` перед публикацией CI также сохраняет промежуточные слои
(`mode=max`). Ошибка записи кеша не останавливает сборку. Кеш доступен до
завершения остальных заданий CI, поэтому его наличие не подтверждает успех релиза.

Для проверки восстановления Core и Billing CI одновременно загружает `postgres:16`
и собирает тестовый образ в отдельном разделе `balagan-application-recovery`.
Сценарий запускается только при успехе обеих команд. GitHub изолирует записи кеша
PR по ссылке `refs/pull/<номер>/merge`. Повторные запуски этого PR могут читать его
кеш. Публикация в GHCR этот тестовый образ не использует.

Задание публикации читает те же разделы, включая `balagan-restore-drill`.
При первом запуске или после вытеснения кеша BuildKit собирает недостающие слои.
Проверить попадания можно по строкам `CACHED` после импорта кеша в логе сборки.
Изменение исходников, которые копируют несколько Dockerfile, может затронуть сразу
несколько образов. При публикации каждый образ получает метку текущей ревизии.
Манифест собирается отдельно из данных текущего запуска.

## Публикация в GHCR после push в main

В задании `Tests / contracts` [тест манифеста](../contracts/tests/test_release_manifest.py) сверяет список сборки и отдельно добавленный `edge` с проверкой Ansible. Обязательны [все девять компонентов](deployment.md#выпуск-из-ghcr). [Тесты роли](../tests/e2e/test_core_registry_release.py) проверяют перенос настроек, выбор образов и команды обновления и отката worker.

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
не нужны. Если организация ограничивает Actions, нужно разрешить
`actions/checkout`, `actions/setup-python`, `docker/setup-buildx-action` и
`crazy-max/ghaction-github-runtime` по закреплённым SHA. Последнее действие
передаёт Buildx переменные доступа к кешу GitHub Actions для команд shell.

Выпуск **не меняет работающие серверы**. Для обновления приложений
оператор передаёт digest manifest и read-only `read:packages` credential в
приватный Vault-файл, затем запускает `deploy-core-release.yml`. Playbook
извлекает manifest, проверяет Compose, создаёт резервную копию и обновляет Core,
Billing, обоих ботов и worker ротации. После обновления Core роль перезапускает
Nginx для обновления адреса Core. Смена образов PostgreSQL и Nginx, сети, volumes,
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
python3.12 -m pytest tests/e2e nodes/ansible/tests nodes/ansible/rotation/tests
```

## Правила ветки и смена видимости

`Require Codex review for main` — правило для ветки по умолчанию (Branch ruleset).
При переходе с Private на Public GitHub отключает правила типа Push ruleset.
Они регулируют отправку изменений в репозиторий и его форки. Требование
`Codex Review Gate` относится к правилам ветки. Для проверки откройте
[правила main](https://github.com/BALAGAN-FAMILY/BALAGAN-STUFF/rules?ref=refs%2Fheads%2Fmain)
и проверьте источник статуса GitHub Actions. На GitHub Free для организаций правила
ветки применяются к публичным репозиториям. При возврате к приватному режиму
потребуется проверить тариф и фактическое применение защиты.
[Смена видимости](https://docs.github.com/en/repositories/managing-your-repositorys-settings-and-features/managing-repository-settings/setting-repository-visibility) · [Доступность правил](https://docs.github.com/en/repositories/configuring-branches-and-merges-in-your-repository/managing-rulesets/about-rulesets)

## Проверка публичных PR

Для PR из форка сначала проверьте допуск запуска Actions и наличие сводки Codex.
В [workflow ревью](../.github/workflows/codex-review-gate.yml) используется
`pull_request_target`. Проверяйте политики организации при изменении видимости
или разрешений. Задание получает `statuses: write` и выполняет скрипт из
`github.workflow_sha`. Сохраняйте эту привязку при изменении workflow.
Выполнение тестов кода автора PR происходит в отдельном `ci.yml`.

Локально логику обработки сводки проверяет команда из корня проекта.

```bash
python -m unittest discover -s .github/scripts -p test_codex_review_gate.py
```

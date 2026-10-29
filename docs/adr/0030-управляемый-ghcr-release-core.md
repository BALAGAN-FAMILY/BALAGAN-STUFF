# ADR 0030: Управляемый GHCR release для действующего Core

**Статус:** Принято
**Дата:** Октябрь 2026

## Контекст

После каждого проверенного push в `main` GitHub Actions публикует набор
digest-пinned образов и OCI `balagan-core-release-manifest`. Сам факт публикации
не должен перезапускать production. Действующий Core использует Compose v2,
внешние Docker-сети, named volumes, on-host TLS/CA и приватные env-файлы.

## Принятое решение

- Отдельный `deploy-core-release.yml` принимает только digest-pinned ссылку на
  manifest и read-only GHCR credential из Ansible Vault.
- Playbook временно авторизуется в GHCR, извлекает `/release-manifest.json`,
  проверяет revision, полный ожидаемый набор компонентов и digest каждой ссылки.
  После операции выполняется `docker logout`.
- До изменения контейнеров он скачивает все четыре application image,
  рендерит новый Compose bundle, запускает существующий PostgreSQL backup и
  запускает read-only preflight.
- Обновляются по очереди только `core`, `billing`, `telegram_bot` и
  `family_bot`. После Core и Billing обязательны loopback health checks. Затем
  edge Nginx перезапускается, чтобы сбросить кеш Docker DNS для пересозданного
  контейнера Core, и проверяется публичный `/health`.
- PostgreSQL, Nginx edge, Docker networks, named volumes, TLS/CA, env-файлы и
  миграции базы данных намеренно не меняются этим playbook. Их образ остаётся
  текущим, даже если manifest содержит новый образ PostgreSQL.
- При ошибке после начала rollout playbook повторно применяет прежние Compose
  sources, сохранённые в release directory. Миграции не запускаются, поэтому
  rollback не требует отката схемы БД.

## Альтернативы

- `docker compose up --pull always` по изменяемому тегу `main`;
- запуск Docker build на Core;
- обновление PostgreSQL, приложений и Nginx одной командой;
- автодеплой из GitHub Actions.

## Почему отклонены

Изменяемый тег не воспроизводим, сборка на production требует write-доступ к
registry, а совместная смена базы/edge/application увеличивает blast radius.
Автодеплой не оставляет оператору точки проверки выбранного digest и окна
обслуживания.

## Последствия

Для обычного application release оператору нужен только manifest digest и
read-only `read:packages` token. Релиз с Alembic-миграцией, PostgreSQL или
Nginx-конфигурацией оформляется отдельной процедурой с согласованным backup и
rollback plan; этот playbook намеренно остановится до таких изменений.

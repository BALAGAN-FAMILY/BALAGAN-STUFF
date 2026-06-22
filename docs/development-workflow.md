# Development Workflow

## Базовые правила

- Никаких прямых push в `main`
- Каждое изменение должно быть привязано к задаче, issue или явному запросу
- Изменения должны оставаться небольшими и ревьюемыми
- Документация обновляется вместе с изменением архитектуры или поведения
- `CHANGELOG.md` должен оставаться осмысленным

## Именование веток

Используется один из форматов:

- `feature/<ticket>-short-name`
- `fix/<ticket>-short-name`
- `infra/<ticket>-short-name`
- `docs/<ticket>-short-name`
- `chore/<ticket>-short-name`

Примеры:

- `docs/1-phase-1-architecture`
- `infra/12-repo-scaffold`
- `feature/24-subscriptions-api-skeleton`

## Commit rules

Используются Conventional Commits:

- `feat: ...`
- `fix: ...`
- `docs: ...`
- `infra: ...`
- `refactor: ...`
- `test: ...`
- `chore: ...`

Нельзя использовать размытые commit subjects вроде `update`, `fix` или `misc`.

## Pull Requests

Каждый PR должен объяснять:

- что изменилось;
- почему это изменилось;
- как это проверить;
- какие есть риски;
- какие follow-up tasks остаются.

PR должен оставаться сфокусированным на одном связанном наборе изменений.

## Ожидания по тестированию

Для documentation/scaffolding PR:

- проверить структуру файлов;
- проверить, что документы соответствуют утвержденной архитектуре;
- проверить ссылки и шаблоны, если они затронуты.

Для code PR позже:

- добавлять или обновлять automated tests;
- документировать manual checks, если automation еще неполная;
- покрывать idempotency-sensitive flows там, где это применимо.

## Обновление документации

Документацию нужно обновлять, если меняются:

- service boundaries;
- internal URLs;
- deployment assumptions;
- security expectations;
- workflow rules;
- implementation decisions, влияющие на других участников.

В актуальном состоянии должны оставаться:

- `README.md`
- `AGENTS.md`
- релевантные файлы в `docs/`
- `CHANGELOG.md`

## Прозрачный workflow задач

После каждого PR команда должна понимать:

- что изменилось;
- почему это изменилось;
- как это проверить;
- какие есть риски;
- какие follow-up tasks остаются.

Если это неясно, PR не готов к merge.

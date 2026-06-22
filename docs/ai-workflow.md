# AI Workflow

## Назначение

AI-агенты могут помогать с документацией, scaffolding, реализацией, review и refactoring. Их работа должна оставаться прозрачной, ограниченной по scope и соответствовать утвержденной архитектуре.

## Обязательные входные данные для AI-задач

Каждая AI-задача должна содержать:

- goal;
- scope;
- non-goals;
- constraints;
- acceptance criteria;
- required validation или tests.

## Обязательный контекст

Перед структурными изменениями AI-агент должен изучить:

- `README.md`
- `AGENTS.md`
- `docs/architecture.md`
- `docs/service-communication.md`
- `docs/development-workflow.md`

## Обязательное поведение

AI-агенты должны:

- сохранять разделение Core API и Subscriptions API в Phase 1;
- не придумывать скрытую архитектуру;
- держать изменения reviewable;
- явно фиксировать assumptions;
- обновлять документацию при изменении структуры;
- не добавлять secrets и real credentials.

## Запрещенное поведение

AI-агенты не должны:

- реализовывать RU Hub в Phase 1 без явного запроса;
- переносить subscription delivery в Core API;
- хардкодить server IPs или production domains;
- обходить PR workflow;
- добавлять business logic в transport handlers.

## Ожидания от review

Изменения, сгенерированные AI, должны проверяться так же строго, как и изменения, сделанные человеком.

Reviewer должен подтвердить:

- соответствие архитектуре;
- соответствие scope;
- соблюдение security hygiene;
- достаточность testing;
- корректность документации.

## Рекомендуемый шаблон AI-задачи

```text
Goal:
Scope:
Non-goals:
Constraints:
Acceptance criteria:
Validation:
```

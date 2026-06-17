# Rejected Runtime Direction

The initial idea of creating a shared local runtime has been rejected for this phase.

Rejected items:

- shared Docker setup;
- `docker compose`;
- FastAPI/PostgreSQL scaffold;
- Alembic runtime;
- shared runtime environment for all developers;
- runtime `packages/config`;
- runtime `packages/shared`;
- health endpoints;
- containers.

## Reason

The team is small, and developer environments can be configured individually.

Right now the higher priority is careful code and data merge planning:

- preserve current BALAGAN production behavior;
- avoid touching users and subscriptions;
- avoid moving secrets or databases;
- choose safe modules one by one.

Runtime infrastructure can be added later as a separate, explicit decision.


# Merge Strategy

The new shared BALAGAN / STUFF repository remains the organizational target for the merge.

The first phase is deliberately conservative:

- move structure, documentation, and safe non-production modules first;
- do not move users;
- do not move databases;
- do not move secrets;
- do not connect 3x-ui;
- do not connect Xray;
- do not deploy.

## Source Roles

BALAGAN remains the base for:

- current production flow;
- Telegram bot behavior;
- web/legal/customer-facing content;
- `balagan-sub`;
- the current customer subscription flow.

StuffNET is used as a source for:

- billing concepts;
- referral concepts;
- backend service patterns;
- admin concepts;
- selected modules after code review and adaptation.

## Subscription Flow

`balagan-sub` and the current customer subscription flow stay unchanged until a separate design and migration decision is made.

3x-ui, Xray, users, payments, active subscriptions, ports, and production configs are not touched during this phase.

## Merge Order

1. Keep the clean repository structure.
2. Bring over audit and planning documents.
3. Build a module map for BALAGAN and StuffNET.
4. Pick the first safe module with no production integrations.
5. Adapt concepts into the new structure.
6. Add tests and documentation before any production-facing work.


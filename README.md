# balagan-platform

`balagan-platform` is the new shared BALAGAN / STUFF repository.

The repository is intended for a gradual, controlled merge of the current BALAGAN project and selected ideas from StuffNET. Production remains in the old BALAGAN repository until a separate migration decision is made.

StuffNET is used as a source of backend ideas, service boundaries, billing/referral patterns, admin concepts, and selected modules after review. BALAGAN remains the reference for the current bot/web experience and production customer subscription flow.

## Current Scope

This repository currently contains only organizational structure and planning documents.

There is intentionally no shared runtime at this stage:

- no Docker;
- no docker compose;
- no FastAPI runtime;
- no PostgreSQL runtime;
- no Alembic runtime;
- no shared runtime config package;
- no shared runtime dependency package;
- no VPN, 3x-ui, Xray, Marzban, payment, user, or subscription integration.

The team is small, so developer environments will be handled individually for now. Runtime infrastructure can be added later as a separate decision.

## Repository Layout

```text
balagan-platform/
├── apps/
│   ├── bot/
│   ├── web/
│   └── admin/
├── services/
│   ├── billing/
│   ├── subscriptions/
│   ├── provisioning/
│   └── analytics/
├── docs/
│   ├── audit/
│   ├── architecture/
│   ├── merge/
│   └── legal/
├── scripts/
│   ├── migration/
│   ├── maintenance/
│   └── backup/
├── README.md
├── .gitignore
└── .env.example
```

## Security Rules

Never commit:

- real `.env` files;
- secrets or tokens;
- user data;
- production databases or dumps;
- payment data;
- 3x-ui, Xray, Marzban, or server configs;
- private keys;
- backups.

Production data and production configuration stay outside this repository.


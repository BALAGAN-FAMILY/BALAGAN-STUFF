# ADR 0006: MVP control plane с Node Agent

**Статус:** Принято

**Дата:** Август 2026

**Заменяет:** ADR 0003 и конфликтующие части ADR 0004

## Контекст

Существующий Provisioner напрямую обращается к management API VPN-нод и
содержит знания о 3x-ui/VLESS. Это требует публичного management surface,
связывает Core с конкретным протоколом и не даёт durable delivery с быстрым
reconnect. Приоритетный baseline зафиксирован в
[`docs/mvp-baseline-and-codex-plan.md`](../mvp-baseline-and-codex-plan.md).

MVP рассчитан на 5–10 нод и примерно 2 000 активных пользователей. Один UUID
пользователя должен быть применён на каждой активной ноде и во всех включённых
inbound instances. Частичный успех допустим и сразу публикуется в подписке.

## Принятое решение

1. Core и PostgreSQL — источник business/desired truth. Inbound runtime —
   источник actual state; Core не объявляет применение до результата/readback.
2. На каждой VPN-ноде работает один непривилегированный Node Agent на Python
   3.12. Нода сама держит одно исходящее mTLS WSS-соединение с Core. HTTPS
   используется для enrollment, ротации сертификата и full snapshot.
3. Durable commands хранятся в PostgreSQL transactional outbox. Доставка —
   at-least-once, observable effect — идемпотентный благодаря `command_id`,
   локальному SQLite journal и `user_generation` fencing.
4. Канонические пользовательские команды v1: `user.upsert`, `user.disable`,
   `user.enable`, `user.delete`. Node Agent durable-сохраняет команду до ACK,
   применяет её ко всем целевым inbound instances и возвращает per-inbound
   effects. Успешные effects не откатываются при частичном сбое.
5. В MVP существующий `vpn-agent 0.1.0` сохраняется как runtime adapter. Один
   generic `legacy_vpn_agent_v0` вызывает его loopback HTTP API по descriptor;
   в Core и Node Agent нет ветвлений по XHTTP/CDN/gRPC.
6. Готовые client configs генерирует inbound-agent. Core хранит их как opaque
   строки и публикует только успешные results. При `suspended` прежние configs
   остаются в subscription response, но credentials отключены на нодах.
7. Отдельный message broker, автоматический privileged Updater и remote shell
   не входят в MVP. Bootstrap и software/OS updates запускает оператор через
   Ansible: canary, `serial: 1`, healthcheck и rollback.
8. VPN data plane не зависит от доступности Core и никогда не проходит через
   Core. Local management API не публикуются наружу.

## Контрактные границы

- Core–Node: `/control/v1`, REST/OpenAPI и JSON messages поверх WSS; minor
  negotiation внутри major v1.
- Node–legacy inbound: frozen adapter `legacy_vpn_agent_v0` и loopback HTTP.
- Node–target inbound: будущий `/v1` HTTP/JSON over UDS; это compatibility
  boundary, а не обязательная реализация этапа MVP.
- Unknown optional fields принимаются. Unknown message/command type никогда не
  выполняется как fallback action.

## Альтернативы

- REST polling без постоянного канала.
- Core/Provisioner напрямую управляет 3x-ui.
- Broker на старте или broker clients на нодах.
- Distributed transaction с rollback всех inbound instances.
- Автоматический privileged Updater и произвольные shell-команды.

## Почему отклонены

Polling ухудшает задержку и reconnect semantics. Прямой доступ Core к 3x-ui
расширяет attack surface и создаёт protocol coupling. Broker не оправдан для
5–10 соединений. Distributed rollback делает частичный сбой опаснее и не даёт
реальной атомарности. Updater/remote shell расширяют privileged surface без
необходимости для MVP.

## Последствия

- ADR 0003 больше не определяет runtime provisioning path; старый Provisioner
  рассматривается как исходный материал для этапа 1.
- Независимость нод и отсутствие VPN-трафика через Core из ADR 0004 сохраняются,
  но управление выполняется через node-initiated control channel.
- Команды могут доставляться повторно, поэтому все реализации обязаны проходить
  replay/dedup compatibility tests.
- Порядок пользовательских эффектов дополнительно защищается per-inbound
  revision fencing, описанным в [ADR 0026](0026-monotonic-command-fencing.md).
- Реальный импорт синтетических URI в Happ пока не подтверждён и остаётся
  production blocker `HAPP_IMPORT_NOT_VERIFIED`.

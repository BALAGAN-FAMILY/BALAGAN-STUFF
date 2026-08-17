# Production gates после локального этапа 4

Ниже перечислены обязательные действия, которые намеренно не выполнялись
локальной реализацией и требуют отдельного подтверждения оператора.

## Блокирующие проверки

- `HAPP_IMPORT_NOT_VERIFIED`: импорт synthetic XHTTP direct, XHTTP CDN и gRPC
  URI в реальный Happ не проверен. До проверки нельзя объявлять client config
  format production-ready.
- Не проверена фактическая схема API установленной версии x-ui для создания
  inbound. Поэтому архивный `ensure_inbound.yml` не включён в rollout path.
- Нужны pinned x-ui artifact/installer digest и canary validation; исполнение
  `master/install.sh` запрещено.
- Для временного IP-only canary подготовлен Core ingress с private CA, mTLS и
  удалением внешнего `X-Balagan-Node-Id`. Перед production всё ещё нужны
  реальные DNS/public TLS, PostgreSQL backup/PITR и Vault secrets.
- Перед первым rollout оператор подставляет реальные wheel digests и отдельный
  last-known-good artifact в Ansible release declaration.

## Разрешённая последовательность после подтверждения

1. Выполнить локальный `rehearse-node-update.yml`.
2. Подготовить одну чистую canary VPN node и вручную проверить x-ui/inbound API.
3. Запустить `deploy-node-agent.yml` только на группе `vpn_canary`.
4. Проверить enrollment, WSS, capability report и synthetic user lifecycle.
5. Выполнить canary update с health/rollback и выдержать observation window.
6. Развернуть отдельный Core/PostgreSQL server.
7. Расширять VPN fleet строго `serial: 1`, `max_fail_percentage: 0`.

Ни один из этих deployment-шагов не запускался в рамках текущей работы.

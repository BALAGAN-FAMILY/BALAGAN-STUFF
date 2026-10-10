# ADR 0025: Сервер подписок без VPN

Статус: Принято. Дата: 10 октября 2026.

MSK1 переводится из VPN-сервера в выделенный subscription edge. Существующие
URL, сертификаты и служебная WSS identity сохраняются. Пользовательский VPN
и управление Xray отключаются. Публично необходимы только 22/TCP (оператор),
80/TCP (ACME/redirect) и 443/TCP (HTTPS subscription).

Служебная запись transport endpoint остаётся в таблице nodes: её удаление
сломало бы доставку subscription.upsert/delete и подтверждение публикации.
Роль subscription_edge определяется зарезервированным pool=subscription-edge
и явно возвращается в NodeResponse; это не VPN-роль. Новая миграция не нужна.
Остальные значения pool, в том числе NULL и production, остаются VPN-ролями.

Core исключает edge из VPN fanout, fanout новых inbound, reconciliation,
публикации VPN configs и проверки готовности VPN assignments. Edge-репликация
и контроль heartbeat остаются. Агент MSK1 работает с пустой descriptors directory.
Старые назначения выводятся из эксплуатации, исторические записи сохраняются;
старые пользовательские подключения MSK1 перестают работать.

VPN agents и x-ui остановлены и отключены от автозапуска; конфигурации панели
сохранены в закрытом архиве для отката, но не обслуживают трафик. Админский
Nginx listener 2053 удаляется, VPN firewall allow rules удаляются. Недопустимо
удалять state subscription edge, TLS certificates или off-host backup storage.

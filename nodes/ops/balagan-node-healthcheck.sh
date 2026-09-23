#!/usr/bin/env bash
set -euo pipefail

xray_binary="${BALAGAN_XRAY_BINARY:-/usr/local/x-ui/bin/xray-linux-amd64}"
xray_config="${BALAGAN_XRAY_CONFIG:-/usr/local/x-ui/bin/config.json}"
compose_file="${BALAGAN_NODE_COMPOSE_FILE:-/opt/balagan/node/docker-compose.yml}"
vpn_agent_services="${BALAGAN_VPN_AGENT_SERVICES:-vpn_agent_xhttp_direct vpn_agent_grpc vpn_agent_vless_tcp}"
vpn_agent_health_urls="${BALAGAN_VPN_AGENT_HEALTH_URLS:-http://127.0.0.1:9101/health http://127.0.0.1:9103/health http://127.0.0.1:9104/health}"
required_tcp_data_ports="${BALAGAN_REQUIRED_TCP_DATA_PORTS:-8443 9443 10443 6443}"
required_udp_data_ports="${BALAGAN_REQUIRED_UDP_DATA_PORTS:-5443}"
required_public_ports="${BALAGAN_REQUIRED_PUBLIC_PORTS:-80 443 2053}"
node_domain="${BALAGAN_NODE_DOMAIN:-}"
panel_path="${BALAGAN_PANEL_PATH:-}"

retry() {
  local attempt
  for attempt in {1..10}; do
    if "$@"; then
      return 0
    fi
    sleep 1
  done
  "$@"
}

retry systemctl is-active --quiet x-ui

running_containers="$(docker compose -f "$compose_file" ps --services --filter status=running)"
for service_name in node_agent $vpn_agent_services; do
  if ! grep -Fxq "$service_name" <<<"$running_containers"; then
    echo "Required Docker service is not running: ${service_name}" >&2
    exit 1
  fi
done

for health_url in $vpn_agent_health_urls; do
  retry curl --fail --silent --show-error --max-time 5 "$health_url" >/dev/null
done

"$xray_binary" run -test -config "$xray_config" >/dev/null

for port in $required_tcp_data_ports; do
  if ! ss -lntH | awk '{print $4}' | grep -Eq "(^|:)${port}$"; then
    echo "Required data-plane listener is missing on port ${port}" >&2
    exit 1
  fi
done

for port in $required_udp_data_ports; do
  if ! ss -lnuH | awk '{print $4}' | grep -Eq "(^|:)${port}$"; then
    echo "Required UDP data-plane listener is missing on port ${port}" >&2
    exit 1
  fi
done

for port in $required_public_ports; do
  if ! ss -lntH | awk '{print $4}' | grep -Eq "(^|:)${port}$"; then
    echo "Required public listener is missing on port ${port}" >&2
    exit 1
  fi
done

if ! ss -lntH | awk '{print $4}' | grep -Eq '^127\.0\.0\.1:2054$'; then
  echo "Internal 3x-ui listener is missing on 127.0.0.1:2054" >&2
  exit 1
fi

if ss -lntH | awk '{print $4}' | grep -Eq '(^0\.0\.0\.0:|^\[::\]:|^\*:|^:::?)2054$'; then
  echo "Internal 3x-ui listener is exposed publicly on port 2054" >&2
  exit 1
fi

if [[ -n "$node_domain" ]]; then
  curl --fail --silent --show-error --max-time 10 \
    --resolve "${node_domain}:443:127.0.0.1" \
    "https://${node_domain}/" >/dev/null
fi

if [[ -n "$node_domain" && -n "$panel_path" ]]; then
  curl --fail --silent --show-error --max-time 10 \
    --resolve "${node_domain}:2053:127.0.0.1" \
    "https://${node_domain}:2053/${panel_path#/}" >/dev/null
fi

if ss -lntH | awk '{print $4}' | grep -Eq '^(0\.0\.0\.0|\*|\[::\]|::):2096$'; then
  echo "Subscription edge listener must remain loopback-only on port 2096" >&2
  exit 1
fi

if [[ "${BALAGAN_SUBSCRIPTION_EDGE_ENABLED:-false}" == "true" ]]; then
  retry curl --fail --silent --show-error --max-time 5 \
    http://127.0.0.1:2096/healthz >/dev/null
fi

printf 'BALAGAN node health check passed\n'

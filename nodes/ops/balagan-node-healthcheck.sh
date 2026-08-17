#!/usr/bin/env bash
set -euo pipefail

xray_binary="${BALAGAN_XRAY_BINARY:-/usr/local/x-ui/bin/xray-linux-amd64}"
xray_config="${BALAGAN_XRAY_CONFIG:-/usr/local/x-ui/bin/config.json}"
vpn_agent_services="${BALAGAN_VPN_AGENT_SERVICES:-vpn-agent@xhttp-direct vpn-agent@grpc}"
vpn_agent_health_urls="${BALAGAN_VPN_AGENT_HEALTH_URLS:-http://127.0.0.1:9101/health http://127.0.0.1:9103/health}"
required_data_ports="${BALAGAN_REQUIRED_DATA_PORTS:-443 9443}"

read -r -a service_names <<<"$vpn_agent_services"
systemctl is-active --quiet x-ui balagan-node-agent "${service_names[@]}"

for health_url in $vpn_agent_health_urls; do
  curl --fail --silent --show-error --max-time 5 "$health_url" >/dev/null
done

"$xray_binary" run -test -config "$xray_config" >/dev/null

for port in $required_data_ports; do
  if ! ss -lntH | awk '{print $4}' | grep -Eq "(^|:)${port}$"; then
    echo "Required data-plane listener is missing on port ${port}" >&2
    exit 1
  fi
done

if ss -lntH | awk '{print $4}' | grep -Eq '(^|:)2096$'; then
  echo "Unexpected public 3x-ui subscription listener on port 2096" >&2
  exit 1
fi

printf 'BALAGAN node health check passed\n'

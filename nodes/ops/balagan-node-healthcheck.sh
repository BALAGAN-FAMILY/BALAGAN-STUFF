#!/usr/bin/env bash
set -euo pipefail

xray_binary="${BALAGAN_XRAY_BINARY:-/usr/local/x-ui/bin/xray-linux-amd64}"
xray_config="${BALAGAN_XRAY_CONFIG:-/usr/local/x-ui/bin/config.json}"
vpn_agent_health_url="${BALAGAN_VPN_AGENT_HEALTH_URL:-http://127.0.0.1:9101/health}"

systemctl is-active --quiet x-ui balagan-node-agent vpn-agent@xhttp-direct
curl --fail --silent --show-error --max-time 5 "$vpn_agent_health_url" >/dev/null
"$xray_binary" run -test -config "$xray_config" >/dev/null

if ss -lntH | awk '{print $4}' | grep -Eq '(^|:)2096$'; then
  echo "Unexpected public 3x-ui subscription listener on port 2096" >&2
  exit 1
fi

printf 'BALAGAN node health check passed\n'

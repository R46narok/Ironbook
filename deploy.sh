#!/bin/bash
# Build and (re)start Ironbook on the local Podman machine. Data lives in the ironbook-data volume.
set -euo pipefail
export PATH=/opt/podman/bin:$PATH
cd "$(dirname "$0")"
podman machine inspect --format '{{.State}}' | grep -q running || podman machine start
podman build -t ironbook:local .
podman volume exists ironbook-data || podman volume create ironbook-data
podman rm -f ironbook >/dev/null 2>&1 || true
# Loopback port 8711 feeds tailscale serve; the Tailscale IP gets 8710 (Podman cannot publish the same host port twice).
TS_IP=$(tailscale ip -4 2>/dev/null || true)
# This machine's MagicDNS name (e.g. host.tailnet-name.ts.net) and short host name.
TS_DNS=$(tailscale status --json 2>/dev/null | python3 -c 'import json,sys; print(json.load(sys.stdin)["Self"]["DNSName"].rstrip("."))' 2>/dev/null || true)
TS_SHORT=${TS_DNS%%.*}
HOSTS="localhost,localhost:*,127.0.0.1,127.0.0.1:*"
for h in $TS_SHORT $TS_DNS $TS_IP; do HOSTS="$HOSTS,$h,$h:*"; done
TS_PUBLISH=()
[ -n "$TS_IP" ] && TS_PUBLISH=(-p "$TS_IP:8710:8000")
podman run -d --name ironbook --restart=always \
  -p 127.0.0.1:8711:8000 "${TS_PUBLISH[@]}" -v ironbook-data:/data \
  -e IRONBOOK_TZ="$(readlink /etc/localtime | sed 's#.*/zoneinfo/##')" \
  -e IRONBOOK_ALLOWED_HOSTS="$HOSTS" \
  ironbook:local
# Tailnet-only proxies by name (persist in tailscaled; re-applying is harmless).
tailscale serve --bg --https=443 http://127.0.0.1:8711 >/dev/null
tailscale serve --bg --http=80 http://127.0.0.1:8711 >/dev/null
echo "Up: https://${TS_DNS:-?}  http://${TS_DNS:-?}  http://${TS_IP:-?}:8710  http://127.0.0.1:8711"

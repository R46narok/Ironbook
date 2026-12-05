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
TS_PUBLISH=()
[ -n "$TS_IP" ] && TS_PUBLISH=(-p "$TS_IP:8710:8000")
podman run -d --name ironbook --restart=always \
  -p 127.0.0.1:8711:8000 "${TS_PUBLISH[@]}" -v ironbook-data:/data \
  -e IRONBOOK_TZ="$(readlink /etc/localtime | sed 's#.*/zoneinfo/##')" \
  -e IRONBOOK_ALLOWED_HOSTS="localhost,localhost:*,127.0.0.1,127.0.0.1:*,air,air:*,air.tailb5958c.ts.net,air.tailb5958c.ts.net:*,${TS_IP:-100.95.48.85},${TS_IP:-100.95.48.85}:*" \
  ironbook:local
# Tailnet-only proxies by name (persist in tailscaled; re-applying is harmless).
tailscale serve --bg --https=443 http://127.0.0.1:8711 >/dev/null
tailscale serve --bg --http=80 http://127.0.0.1:8711 >/dev/null
echo "Up: https://air.tailb5958c.ts.net  http://air.tailb5958c.ts.net  http://${TS_IP:-?}:8710"

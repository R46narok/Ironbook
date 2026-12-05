#!/bin/bash
# Build and (re)start Ironbook on the local Podman machine. Data lives in the ironbook-data volume.
set -euo pipefail
export PATH=/opt/podman/bin:$PATH
cd "$(dirname "$0")"
podman machine inspect --format '{{.State}}' | grep -q running || podman machine start
podman build -t ironbook:local .
podman volume exists ironbook-data || podman volume create ironbook-data
podman rm -f ironbook >/dev/null 2>&1 || true
podman run -d --name ironbook --restart=always \
  -p 127.0.0.1:8710:8000 -v ironbook-data:/data \
  -e IRONBOOK_ALLOWED_HOSTS="localhost,localhost:*,127.0.0.1,127.0.0.1:*,air.tailb5958c.ts.net,air.tailb5958c.ts.net:*" \
  ironbook:local
echo "Up: http://127.0.0.1:8710  (tailnet: https://air.tailb5958c.ts.net via 'tailscale serve')"

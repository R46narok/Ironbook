#!/bin/bash
# Ship the current code to the Lightsail server (Hybrd in the cloud) and restart it. Data stays in
# /var/lib/ironbook on the server. Server setup and backups: see README "Cloud (AWS Lightsail)".
set -euo pipefail
cd "$(dirname "$0")"
# Server address lives in .deploy.env (git-ignored), e.g. IRONBOOK_SSH=ubuntu@1.2.3.4
[ -f .deploy.env ] && . ./.deploy.env
HOST=${IRONBOOK_SSH:?set IRONBOOK_SSH in .deploy.env}
KEY=${IRONBOOK_SSH_KEY:-$HOME/.ssh/ironbook-lightsail.pem}
COPYFILE_DISABLE=1 tar czf - --no-xattrs --exclude __pycache__ app requirements.txt | ssh -i "$KEY" "$HOST" 'cat > /tmp/ironbook.tgz'
ssh -i "$KEY" "$HOST" 'sudo bash -s' <<'REMOTE'
set -euo pipefail
cd /opt/ironbook
rm -rf app.new && mkdir app.new && tar xzf /tmp/ironbook.tgz -C app.new && rm /tmp/ironbook.tgz
[ -d venv ] || python3 -m venv venv
if ! cmp -s app.new/requirements.txt requirements.txt; then venv/bin/pip install -q --no-cache-dir -r app.new/requirements.txt; cp app.new/requirements.txt .; fi
rm -rf app && mv app.new/app app && rm -rf app.new
chown -R root: /opt/ironbook
systemctl enable -q ironbook caddy
systemctl restart ironbook
for i in $(seq 1 30); do curl -sf http://127.0.0.1:8000/api/health >/dev/null && echo "Hybrd up" && exit 0; sleep 1; done
journalctl -u ironbook -n 30 --no-pager; exit 1
REMOTE

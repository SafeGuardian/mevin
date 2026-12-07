#!/usr/bin/env bash
# Install or update Mevin on a Linux server over SSH from this checkout, as one systemd service (`mevin serve`).
#   deploy/deploy-ssh.sh root@host
# Settings (environment variables):
#   MEVIN_PREFIX    install folder, default /opt/mevin (source in src/, environment in venv/, browsers in browsers/)
#   MEVIN_USER      service user, default mevin
#   MEVIN_ENV_FILE  settings file read by the service, default /etc/mevin.env (created with a new password if missing)
#   MEVIN_EXTRAS    extras to install, default all
#   MEVIN_REPLACES  older systemd units to stop and disable after the new service starts
#   SSH_KEY         private key for ssh
# Before the update the data folder, without workspace/ and vm/, is saved to /var/backups/mevin-<time>.tgz.
set -euo pipefail
HOST=${1:?usage: deploy/deploy-ssh.sh root@host}
PREFIX=${MEVIN_PREFIX:-/opt/mevin}; SUSER=${MEVIN_USER:-mevin}; ENVF=${MEVIN_ENV_FILE:-/etc/mevin.env}
EXTRAS=${MEVIN_EXTRAS:-all}; REPLACES=${MEVIN_REPLACES:-}
SSH=(ssh -o StrictHostKeyChecking=accept-new); [ -n "${SSH_KEY:-}" ] && SSH+=(-i "$SSH_KEY")
cd "$(dirname "$0")/.."
read -r -d '' REMOTE <<'SCRIPT' || true
set -euo pipefail
IN=$(mktemp -d); tar xzf - -C "$IN"
if [ ! -f "$ENVF" ]; then
  umask 077
  printf "MEVIN_DATA=/var/lib/mevin\nMEVIN_PUBLIC_URL=http://127.0.0.1:8031\nMEVIN_ADMIN_PASSWORD=%s\nMEVIN_SECRET=%s\n" "$(openssl rand -base64 15 | tr -d '/+=')" "$(openssl rand -hex 32)" > "$ENVF"
  umask 022
fi
DATA=$(sed -n 's/^MEVIN_DATA=//p' "$ENVF" | head -1); DATA=${DATA:-$(sed -n 's/^MIRAGE_DATA=//p' "$ENVF" | head -1)}; DATA=${DATA:-/var/lib/mevin}
id "$SUSER" >/dev/null 2>&1 || useradd --system --home "$DATA" --shell /bin/bash "$SUSER"
mkdir -p "$DATA" /var/backups
if [ -n "$(ls -A "$DATA" 2>/dev/null)" ]; then
  B=/var/backups/mevin-$(date +%Y%m%d-%H%M%S).tgz
  rc=0; (umask 077; tar czf "$B" -C "$DATA" --exclude ./workspace --exclude ./vm .) || rc=$?
  [ "$rc" -le 1 ] || { echo "backup failed (tar exit $rc), nothing changed" >&2; exit 1; }  # 1 = a live file changed while read
  echo "backup: $B"
fi
mkdir -p "$PREFIX"; rm -rf "$PREFIX/src"; mv "$IN" "$PREFIX/src"; chmod 755 "$PREFIX/src"
[ -x "$PREFIX/venv/bin/python" ] || python3 -m venv "$PREFIX/venv"
"$PREFIX/venv/bin/pip" install -q --upgrade -c "$PREFIX/src/deploy/constraints.txt" "$PREFIX/src[$EXTRAS]"
if [ -x "$PREFIX/venv/bin/playwright" ]; then
  if [ -d "$PREFIX/browsers" ]; then dep=""; else dep="--with-deps"; fi
  PLAYWRIGHT_BROWSERS_PATH="$PREFIX/browsers" "$PREFIX/venv/bin/playwright" install $dep chromium >/dev/null 2>&1 \
    || echo "warning: browser download failed; the browser tools stay off until 'playwright install chromium' succeeds"
fi
chown -R "$SUSER:$SUSER" "$DATA"
cat > /etc/systemd/system/mevin.service <<UNIT
[Unit]
Description=Mevin (web panel, API, phone and PC sync, background tasks)
After=network-online.target
Wants=network-online.target

[Service]
User=$SUSER
Group=$SUSER
WorkingDirectory=$DATA
EnvironmentFile=$ENVF
Environment=MEVIN_BROWSERS=$PREFIX/browsers
ExecStart=$PREFIX/venv/bin/mevin serve --host 127.0.0.1 --port 8031 --api-port 8030
Restart=on-failure
RestartSec=5

[Install]
WantedBy=multi-user.target
UNIT
systemctl daemon-reload
for u in $REPLACES; do systemctl disable -q --now "$u" 2>/dev/null || true; done
systemctl enable -q mevin
systemctl restart mevin
for i in $(seq 30); do curl -fs -o /dev/null http://127.0.0.1:8031/ && break; sleep 1; done
systemctl is-active mevin
curl -fs -o /dev/null -w "panel HTTP %{http_code}\n" http://127.0.0.1:8031/
SCRIPT
tar czf - --exclude __pycache__ --exclude '*.egg-info' --exclude build mevin deploy pyproject.toml README.md | \
  "${SSH[@]}" "$HOST" "PREFIX='$PREFIX' SUSER='$SUSER' ENVF='$ENVF' EXTRAS='$EXTRAS' REPLACES='$REPLACES' bash -c $(printf %q "$REMOTE")"

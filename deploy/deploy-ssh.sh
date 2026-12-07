#!/usr/bin/env bash
# Install or update Mevin on a Linux server over SSH from this checkout, as one systemd service (`mevin serve`).
#   deploy/deploy-ssh.sh root@host
# Settings (environment variables):
#   MEVIN_PREFIX    install folder, default /opt/mevin (two slots slots/a, slots/b with src/ and venv/; current -> the live one; browsers/)
#   MEVIN_USER      service user, default mevin
#   MEVIN_ENV_FILE  settings file read by the service, default /etc/mevin.env (created with a new password if missing)
#   MEVIN_EXTRAS    extras to install, default all
#   MEVIN_REPLACES  older systemd units to stop and disable after the new service starts
#   MEVIN_DRAIN_TIMEOUT  seconds to wait for running tasks to finish their current step before the restart, default 900
#   SSH_KEY         private key for ssh
# Before the update the data folder, without workspace/ and vm/, is saved to /var/backups/mevin-<time>.tgz.
set -euo pipefail
HOST=${1:?usage: deploy/deploy-ssh.sh root@host}
PREFIX=${MEVIN_PREFIX:-/opt/mevin}; SUSER=${MEVIN_USER:-mevin}; ENVF=${MEVIN_ENV_FILE:-/etc/mevin.env}
EXTRAS=${MEVIN_EXTRAS:-all}; REPLACES=${MEVIN_REPLACES:-}; DRAIN=${MEVIN_DRAIN_TIMEOUT:-900}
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
# Two install slots: the new version goes into the one the service is not running from, so the live process never
# imports a half-replaced package; the switch is the `current` link.
mkdir -p "$PREFIX/slots"
case "$(readlink -f "$PREFIX/current" 2>/dev/null)" in "$PREFIX/slots/a") SLOT=b ;; *) SLOT=a ;; esac
S="$PREFIX/slots/$SLOT"; mkdir -p "$S"
rm -rf "$S/src"; mv "$IN" "$S/src"; chmod 755 "$PREFIX" "$PREFIX/slots" "$S" "$S/src"
[ -x "$S/venv/bin/python" ] || python3 -m venv "$S/venv"
"$S/venv/bin/pip" install -q --upgrade -c "$S/src/deploy/constraints.txt" "$S/src[$EXTRAS]"
echo "installed into slot $SLOT"
if [ -x "$S/venv/bin/playwright" ]; then
  if [ -d "$PREFIX/browsers" ]; then dep=""; else dep="--with-deps"; fi
  PLAYWRIGHT_BROWSERS_PATH="$PREFIX/browsers" "$S/venv/bin/playwright" install $dep chromium >/dev/null 2>&1 \
    || echo "warning: browser download failed; the browser tools stay off until 'playwright install chromium' succeeds"
fi
chown -R "$SUSER:$SUSER" "$DATA"
# The ports belong to systemd, not to the process: during a restart connections wait in the queue, none is refused.
for x in web:8031 api:8030; do
cat > "/etc/systemd/system/mevin-${x%%:*}.socket" <<UNIT
[Unit]
Description=Mevin ${x%%:*} port (kept open while the service restarts)

[Socket]
ListenStream=127.0.0.1:${x#*:}
FileDescriptorName=${x%%:*}
Service=mevin.service
Backlog=1024

[Install]
WantedBy=sockets.target
UNIT
done
cat > /etc/systemd/system/mevin.service <<UNIT
[Unit]
Description=Mevin (web panel, API, phone and PC sync, background tasks)
After=network-online.target mevin-web.socket mevin-api.socket
Wants=network-online.target
Requires=mevin-web.socket mevin-api.socket

[Service]
User=$SUSER
Group=$SUSER
WorkingDirectory=$DATA
EnvironmentFile=$ENVF
Environment=MEVIN_BROWSERS=$PREFIX/browsers
ExecStart=$PREFIX/current/venv/bin/mevin serve --host 127.0.0.1 --port 8031 --api-port 8030
Restart=on-failure
RestartSec=2
TimeoutStopSec=60

[Install]
WantedBy=multi-user.target
UNIT
# Drain: the running service finishes the current model step of every task and keeps the panel up; after the
# restart the tasks continue on the new version. Only a process that wrote drain.pid knows SIGUSR1.
PID=$(systemctl show -p MainPID --value mevin 2>/dev/null || echo 0)
if [ "${PID:-0}" != 0 ] && [ "$(cat "$DATA/drain.pid" 2>/dev/null)" = "$PID" ]; then
  rm -f "$DATA/drained"; kill -USR1 "$PID"; T0=$(date +%s)
  while [ ! -f "$DATA/drained" ] && [ $(( $(date +%s) - T0 )) -lt "$DRAIN" ] && kill -0 "$PID" 2>/dev/null; do sleep 1; done
  if [ -f "$DATA/drained" ]; then echo "drained in $(( $(date +%s) - T0 )) s"; else echo "drain timeout, restarting anyway"; fi
fi
ln -sfn "$S" "$PREFIX/current.new" && mv -T "$PREFIX/current.new" "$PREFIX/current"
systemctl daemon-reload
for u in $REPLACES; do systemctl disable -q --now "$u" 2>/dev/null || true; done
systemctl enable -q mevin mevin-web.socket mevin-api.socket
T0=$(date +%s%N)
if systemctl is-active -q mevin-web.socket && systemctl is-active -q mevin-api.socket; then
  systemctl restart mevin
else  # first time: the running process still owns the ports
  systemctl stop mevin; systemctl start mevin-web.socket mevin-api.socket; systemctl start mevin
fi
for i in $(seq 300); do curl -fs -o /dev/null http://127.0.0.1:8031/ && break; sleep 0.1; done
echo "restart gap $(( ($(date +%s%N) - T0) / 1000000 )) ms"
systemctl is-active mevin
rm -rf "$PREFIX/src" "$PREFIX/venv"  # the layout before slots
curl -fs -o /dev/null -w "panel HTTP %{http_code}\n" http://127.0.0.1:8031/
SCRIPT
tar czf - --exclude __pycache__ --exclude '*.egg-info' --exclude build mevin deploy pyproject.toml README.md | \
  "${SSH[@]}" "$HOST" "PREFIX='$PREFIX' SUSER='$SUSER' ENVF='$ENVF' EXTRAS='$EXTRAS' REPLACES='$REPLACES' DRAIN='$DRAIN' bash -c $(printf %q "$REMOTE")"

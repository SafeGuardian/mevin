#!/usr/bin/env bash
# Install or update Mevin on a Linux server over SSH from this checkout, with slotswap (deploy.toml):
# two install slots, ports held by systemd, running tasks drained and resumed, health check with automatic rollback.
#   deploy/deploy-ssh.sh root@host            deploy
#   deploy/deploy-ssh.sh root@host status     or rollback
# Settings (environment variables):
#   MEVIN_PREFIX    install folder, default /opt/mevin
#   MEVIN_USER      service user, default mevin
#   MEVIN_ENV_FILE  settings file read by the service, default /etc/mevin.env (created with a new password if missing)
#   MEVIN_EXTRAS    extras to install, default all
#   MEVIN_REPLACES  older systemd units to stop and disable on deploy
#   MEVIN_DRAIN_TIMEOUT  seconds to wait for running tasks to finish their current step, default 900
#   SSH_KEY         private key for ssh
# Before the update the data folder, without workspace/ and vm/, is saved to /var/backups/mevin-<time>.tgz.
set -euo pipefail
HOST=${1:?usage: deploy/deploy-ssh.sh root@host [deploy|status|rollback]}
ACTION=${2:-deploy}
cd "$(dirname "$0")/.."
# 0.1.1: a rollback to a slot installed by the old script also restores its unit files
v=$(slotswap --version 2>/dev/null | awk '{print $2}')
printf '0.1.1\n%s\n' "$v" | sort -VC 2>/dev/null && [ -n "$v" ] || {
  echo "slotswap 0.1.1 or newer is needed: pipx install --force git+https://github.com/SafeGuardian/slotswap" >&2; exit 1; }
q() { python3 -c 'import json, sys; print(json.dumps(sys.argv[1]))' "$1"; }  # a TOML string
args=(-c deploy.toml)
[ -n "${MEVIN_PREFIX:-}" ] && args+=(--set "prefix=$(q "$MEVIN_PREFIX")")
[ -n "${MEVIN_USER:-}" ] && args+=(--set "service.user=$(q "$MEVIN_USER")")
[ -n "${MEVIN_ENV_FILE:-}" ] && args+=(--set "service.env_file=$(q "$MEVIN_ENV_FILE")")
[ -n "${MEVIN_DRAIN_TIMEOUT:-}" ] && args+=(--set "drain.timeout=$MEVIN_DRAIN_TIMEOUT")
if [ -n "${MEVIN_REPLACES:-}" ]; then
  args+=(--set "service.replaces=$(python3 -c 'import json, sys; print(json.dumps(sys.argv[1].split()))' "$MEVIN_REPLACES")")
fi
if [ -n "${MEVIN_EXTRAS:-}" ] && [ "$MEVIN_EXTRAS" != all ]; then
  args+=(--set "install.commands=$(python3 - "$MEVIN_EXTRAS" <<'PY'
import json, sys, tomllib
c = tomllib.load(open("deploy.toml", "rb"))["install"]["commands"]
print(json.dumps([x.replace("'./src[all]'", f"'./src[{sys.argv[1]}]'") for x in c]))
PY
)")
fi
# 0.1.2: children left after Mevin exits (a stuck shell, the browser) are killed at once, not after TimeoutStopSec
printf '0.1.2\n%s\n' "$v" | sort -VC 2>/dev/null && args+=(--set 'service.kill_mode="mixed"')
[ -n "${SSH_KEY:-}" ] && args+=(-i "$SSH_KEY")
exec slotswap "$ACTION" "$HOST" "${args[@]}"

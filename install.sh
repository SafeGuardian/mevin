#!/bin/sh
# Mevin installer: one command, no root needed.
#   sh install.sh                  # core + recommended extras into ~/.local/share/mevin/venv, command ~/.local/bin/mevin
#   MEVIN_EXTRAS=all sh install.sh # + browser (Playwright Chromium) and SSH
#   sh install.sh --service        # also a systemd service (user service, or system service when run as root)
#   MEVIN_MODEL_URL=https://api.openai.com/v1 MEVIN_MODEL_KEY=sk-… sh install.sh   # model set up without questions
set -eu
EXTRAS="${MEVIN_EXTRAS:-recommended}"
SRC="${MEVIN_SOURCE:-}"
HOME_DIR="${MEVIN_HOME:-$HOME/.local/share/mevin}"
BIN_DIR="${MEVIN_BIN:-$HOME/.local/bin}"
SERVICE=0
for a in "$@"; do case "$a" in --service) SERVICE=1 ;; --extras=*) EXTRAS="${a#--extras=}" ;; --source=*) SRC="${a#--source=}" ;; esac; done

say() { printf '\033[1m==>\033[0m %s\n' "$*"; }
die() { printf 'Ошибка: %s\n' "$*" >&2; exit 1; }

PY=""
for c in python3.13 python3.12 python3.11 python3; do
  if command -v "$c" >/dev/null 2>&1 && "$c" -c 'import sys; sys.exit(sys.version_info < (3, 11))' 2>/dev/null; then PY="$c"; break; fi
done
[ -n "$PY" ] || die "нужен Python 3.11 или новее (Debian/Ubuntu: sudo apt install python3 python3-venv)"
"$PY" -c 'import venv, ensurepip' 2>/dev/null || die "нет модуля venv (Debian/Ubuntu: sudo apt install python3-venv)"

if [ -z "$SRC" ]; then
  HERE=$(cd "$(dirname "$0")" 2>/dev/null && pwd || echo "")
  if [ -n "$HERE" ] && [ -f "$HERE/pyproject.toml" ] && [ -d "$HERE/mevin" ]; then SRC="$HERE"; else SRC="git+https://github.com/SafeGuardian/mevin.git"; fi
fi

say "Python: $($PY --version), источник: $SRC, дополнения: $EXTRAS"
mkdir -p "$HOME_DIR" "$BIN_DIR"
"$PY" -m venv "$HOME_DIR/venv"
"$HOME_DIR/venv/bin/pip" install -q --upgrade pip
case "$SRC" in git+*) PKG="mevin[$EXTRAS] @ $SRC" ;; *) PKG="$SRC[$EXTRAS]" ;; esac
"$HOME_DIR/venv/bin/pip" install -q "$PKG"
ln -sf "$HOME_DIR/venv/bin/mevin" "$BIN_DIR/mevin"
case ",$EXTRAS," in *,all,*|*,browser,*) say "Скачиваю Chromium для браузера агента"; "$HOME_DIR/venv/bin/python" -m playwright install chromium || true ;; esac

[ -f "${MEVIN_ENV_FILE:-$HOME/.config/mevin/mevin.env}" ] || "$BIN_DIR/mevin" setup --yes

if [ "$SERVICE" = 1 ] && command -v systemctl >/dev/null 2>&1; then
  if [ "$(id -u)" = 0 ]; then UNIT=/etc/systemd/system/mevin.service; CTL="systemctl"; WANT=multi-user.target
  else UNIT="$HOME/.config/systemd/user/mevin.service"; CTL="systemctl --user"; WANT=default.target; mkdir -p "$(dirname "$UNIT")"; fi
  cat > "$UNIT" <<UNITEOF
[Unit]
Description=Mevin AI agent panel
After=network-online.target

[Service]
ExecStart=$HOME_DIR/venv/bin/mevin serve
Restart=on-failure
RestartSec=5
Environment=MEVIN_ENV_FILE=${MEVIN_ENV_FILE:-$HOME/.config/mevin/mevin.env}

[Install]
WantedBy=$WANT
UNITEOF
  $CTL daemon-reload && $CTL enable --now mevin
  [ "$(id -u)" = 0 ] || loginctl enable-linger "$(id -un)" 2>/dev/null || true
  say "Служба mevin запущена ($UNIT)"
fi

say "Готово. Команда: $BIN_DIR/mevin"
case ":$PATH:" in *":$BIN_DIR:"*) ;; *) echo "Добавьте в PATH: export PATH=\"$BIN_DIR:\$PATH\"" ;; esac
ENVF="${MEVIN_ENV_FILE:-$HOME/.config/mevin/mevin.env}"
[ "$SERVICE" = 1 ] || echo "Запуск: mevin serve"
echo "Панель: http://127.0.0.1:${MEVIN_PORT:-8031}$(grep -h '^MEVIN_PUBLIC_URL=' "$ENVF" 2>/dev/null | sed 's/^MEVIN_PUBLIC_URL=/  (публичный адрес: /; s/$/)/')"
grep -h '^MEVIN_ADMIN_PASSWORD=' "$ENVF" 2>/dev/null | sed 's/^MEVIN_ADMIN_PASSWORD=/Пароль панели: /' || true
echo "Дальше: откройте панель, мастер первого входа поможет подключить модель, телефон и ПК. Проверка: mevin doctor"

# Install

Mevin needs Python 3.11 or newer. Only three packages are required: FastAPI, Uvicorn and HTTPX. Everything heavy
(browser, MCP, SSH) is an optional extra, see [extras.md](extras.md).

## Install script (recommended)

```sh
git clone git@github.com:SafeGuardian/mevin.git && cd mevin
sh install.sh
```

It needs no root. It creates a virtual environment in `~/.local/share/mevin/venv`, puts the `mevin` command in
`~/.local/bin`, and runs `mevin setup --yes` on the first install. That prints the generated panel password.

| Option | Effect |
|---|---|
| `--service` | Also installs a systemd service: a user service, or a system service when run as root |
| `--extras=LIST` or `MEVIN_EXTRAS=LIST` | Extras to install, default `recommended`; `all` adds the browser and SSH |
| `--source=PATH_OR_URL` or `MEVIN_SOURCE` | Where to install from, default this checkout |
| `MEVIN_HOME`, `MEVIN_BIN` | Other folders for the environment and the command |

With `all` or `browser` the script also downloads Chromium for the agent's browser.

When the repository becomes reachable without a token, the same script works as a one-liner:

```sh
curl -fsSL https://raw.githubusercontent.com/SafeGuardian/mevin/main/install.sh | sh
```

While the repository is private this URL returns 404.

## pipx

```sh
pipx install ./mevin                   # core only
pipx install './mevin[recommended]'    # MCP, schedules, vault, QR, SOCKS
mevin setup
mevin serve
```

## Docker

```sh
cd mevin
MEVIN_ADMIN_PASSWORD='choose-a-password' MEVIN_PUBLIC_URL=https://mevin.example.com docker compose up -d
```

The panel listens on `127.0.0.1:8031`; data lives in the `mevin-data` volume (`/data` in the container).

## systemd

`sh install.sh --service` writes and starts the unit. To check it:

```sh
systemctl --user status mevin     # installed as a normal user
systemctl status mevin            # installed as root
journalctl --user -u mevin -f     # logs
```

A user service stops when you log out unless lingering is on: `loginctl enable-linger $USER`.

## Behind nginx with HTTPS

The phone app, PC agents and GigaCode need an address they can reach. Put Mevin behind nginx with a certificate and
set `MEVIN_PUBLIC_URL` to that address. A complete example is in
[deploy/nginx-example.conf](../deploy/nginx-example.conf). It proxies to `127.0.0.1:8031`, turns on gzip and allows
uploads up to 110 MB. Streaming needs `proxy_buffering off`, which the example sets.

## Update

```sh
cd mevin && git pull && sh install.sh     # keeps your settings and data
systemctl --user restart mevin            # if it runs as a service
```

On a server installed with `deploy/deploy-ssh.sh`, run the same script again. It installs the new version next to
the running one, waits until every running task finishes its current model step (up to `MEVIN_DRAIN_TIMEOUT`, 900 s),
then restarts. The panel stays up while it waits. The ports belong to systemd (`mevin-web.socket`, `mevin-api.socket`),
so during the restart of a few seconds requests wait instead of failing, and the tasks continue on the new version
from where they stopped.

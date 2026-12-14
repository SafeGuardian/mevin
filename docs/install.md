# Install

Mevin needs Python 3.11 or newer. Only three packages are required: FastAPI, Uvicorn and HTTPX. Everything heavy
(browser, MCP, SSH) is an optional extra, see [extras.md](extras.md).

## Install script (recommended)

```sh
git clone https://github.com/SafeGuardian/mevin.git && cd mevin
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

For a reachable public checkout, the script can also be downloaded directly. Review it before execution:

```sh
curl -fsSL https://raw.githubusercontent.com/SafeGuardian/mevin/main/install.sh | sh
```

For private or restricted mirrors, clone with authorized Git credentials instead. Pin a reviewed commit for controlled deployments.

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

On a server installed with `deploy/deploy-ssh.sh`, run the same script again. It needs
[slotswap](https://github.com/SafeGuardian/slotswap) 0.1.1 or newer on your machine (`pipx install git+https://github.com/SafeGuardian/slotswap`);
the settings are in `deploy.toml`. It installs the new version next to
the running one, waits until every running task finishes its current model step (up to `MEVIN_DRAIN_TIMEOUT`, 900 s),
then restarts. The panel stays up while it waits. The ports belong to systemd (`mevin-web.socket`, `mevin-api.socket`),
so new connections may queue during restart and drained tasks can resume. Existing connections may still disconnect; this is not a guarantee of zero downtime.
If the new version does not answer on `http://127.0.0.1:8031/` within 90 s, the previous one is started again.
`deploy/deploy-ssh.sh root@host rollback` goes back by hand, `status` shows both slots.

## After installation

1. Configure the model and validate the endpoint in the panel.
2. Set an appropriate security level; for sensitive work prefer Maximum with additional host/network isolation.
3. Set up an independent vault key if you need secrets; see [security](security.md#move-to-an-independent-key).
4. Add only trusted MCP servers, PCs and skills.
5. Back up the data directory and separately protected key material before upgrades.

Continue with the [user guide](usage.md).

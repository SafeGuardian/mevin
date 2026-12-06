# Optional extras

Mevin starts with the core packages only. A feature whose extra is missing is turned off, and `mevin doctor` names
the extra to install.

| Extra | Adds | Packages |
|---|---|---|
| `mcp` | MCP servers (stdio and HTTP) as agent tools | `mcp` |
| `cron` | Schedules with cron expressions | `croniter` |
| `vault` | Encrypted secrets the agent uses by reference | `cryptography` |
| `qr` | QR codes for pairing a phone | `segno` |
| `socks` | SOCKS proxies for model and web requests | `socksio` |
| `ssh` | `ssh_exec` to remote servers | `asyncssh`, `cryptography` |
| `browser` | Headless Chromium: pages, clicks, screenshots | `playwright` |
| `recommended` | `mcp`, `cron`, `vault`, `qr`, `socks` | |
| `all` | `recommended` + `ssh` + `browser` + faster Uvicorn | |

```sh
~/.local/share/mevin/venv/bin/pip install 'mevin[browser]' && ~/.local/share/mevin/venv/bin/python -m playwright install chromium
```

Without `qr` the pairing dialog shows the code as text instead of a picture.

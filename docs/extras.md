# Optional extras

Mevin starts with the core packages only. A feature whose extra is missing is turned off, and `mevin doctor` names
the extra to install.

| Extra | Adds | Packages |
|---|---|---|
| `mcp` | MCP servers over Streamable HTTP or SSE as agent tools | `mcp` |
| `cron` | Schedules with cron expressions | `croniter` |
| `vault` | Encrypted secrets the agent uses by reference | `cryptography` |
| `qr` | QR codes for pairing a phone | `segno` |
| `socks` | SOCKS proxies for model and web requests | `socksio` |
| `ssh` | `ssh_exec` to remote servers | `asyncssh`, `cryptography` |
| `browser` | Headless Chromium: pages, clicks, screenshots | `playwright` |
| `code` | Tree-sitter symbol index for about 30 languages (about 180 MB) | `tree-sitter-language-pack` |
| `lsp` | Python language server: references by type, type errors (about 80 MB) | `basedpyright` |
| `socials` | Bots in Slack (Socket Mode); Telegram bots need no extra | `slack-sdk`, `aiohttp` |
| `recommended` | `mcp`, `cron`, `vault`, `qr`, `socks` | |
| `all` | `recommended` + `ssh` + `browser` + `code` + `lsp` + `socials` + faster Uvicorn | |

```sh
~/.local/share/mevin/venv/bin/pip install 'mevin[browser]' && ~/.local/share/mevin/venv/bin/python -m playwright install chromium
```

Without `qr` the pairing dialog shows the code as text instead of a picture.

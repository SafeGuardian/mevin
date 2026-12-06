# Mevin

Mevin is your own AI agent: a web panel, an Android app, your PCs and servers, MCP servers, skills, memory and bots.
It runs on any model with an OpenAI-, Gemini- or Anthropic-compatible API, a local Ollama or Strata server, or the
GigaCode CLI you are already signed in to.

- **Panel:** chats with streaming and visible reasoning, a model per chat, knowledge, skills, MCP, bots, schedules.
- **Phone:** the Mevin Android app pairs with a QR code and syncs chats, skills, knowledge and settings.
- **Computers:** a small agent on a PC or server runs commands there and keeps a folder in sync with the agent's machine.
- **Tools:** terminal, files, browser, Git/GitHub, MCP tools, delegation to sub-agents, playbooks, schedules.
- **GigaCode CLI:** GigaCode can call Mevin over MCP, and Mevin can use GigaCode's models.

## Install

The repository is private, so the one-line installer needs access to it. From a clone:

```sh
git clone git@github.com:SafeGuardian/mevin.git && cd mevin
sh install.sh            # ~/.local/bin/mevin, core + recommended extras
mevin serve              # panel on http://127.0.0.1:8031
```

The installer runs `mevin setup --yes` the first time and prints the panel password. Other ways to install (pipx,
Docker, systemd) are in [docs/install.md](docs/install.md).

## Documentation

| Topic | Page |
|---|---|
| Install: script, pipx, Docker, systemd, nginx | [docs/install.md](docs/install.md) |
| Settings and environment variables | [docs/configuration.md](docs/configuration.md) |
| Optional extras (MCP, browser, SSH, …) | [docs/extras.md](docs/extras.md) |
| Connect a phone, a PC, other clients | [docs/connect.md](docs/connect.md) |
| Models: OpenAI-compatible, Gemini, Anthropic, Strata, GigaCode | [docs/models.md](docs/models.md) |
| GigaCode CLI in both directions | [docs/gigacode.md](docs/gigacode.md) |
| What the agent can do | [docs/tools.md](docs/tools.md) |
| Bots and schedules | [docs/bots.md](docs/bots.md) |
| Security | [docs/security.md](docs/security.md) |
| Problems and fixes | [docs/troubleshooting.md](docs/troubleshooting.md) |

## Commands

| Command | What it does |
|---|---|
| `mevin setup` | First setup: data folder, public address, panel password |
| `mevin serve` | Starts the panel (`--host`, `--port`, `--data`) |
| `mevin doctor` | Shows which extras and tools are installed |
| `mevin token create --name NAME` | A token for an outside client (MCP, scripts) |
| `mevin gigacode connect` | Adds Mevin to GigaCode CLI as an MCP server |
| `mevin pc --server URL --token T --name N` | The PC agent (same as `mevin_pc.py`) |

Mevin is proprietary software of SafeGuardian.

# Connect a phone, a PC and other clients

## Android app

1. In the panel open **Settings → Phones → Connect a phone**. A QR code and a code appear; they are valid for 10 minutes.
2. In the Mevin app choose **Connect to server** and scan the code, or type the server address and the code.

The app syncs chats, knowledge, skills and permitted settings with the panel. In Maximum, sensitive model/provider/agent settings and MCP configuration are excluded from normal sync; manage them in the web panel. The list under **Phones** shows
each device and when it was last seen; **Disconnect** revokes its token.

The phone never deletes connections it has not received: when it sends an empty field or a shorter provider or bot
list, the server keeps its own values and merges lists by id. Delete providers and bots in the panel.

## A PC or server

1. In the panel open **Settings → Computers → Connect a computer** and copy the command.
2. Run it on the PC. With `--install` it installs itself as a service (a system service when run as root) and starts
   with the machine:

```sh
curl -fsSLo mevin_pc.py https://mevin.example.com/api/pc/agent.py
python3 mevin_pc.py --server https://mevin.example.com --token pc_… --name my-pc --install
```

The PC agent connects out to the panel, so the PC needs no open ports. The agent then gets these tools:

| Tool | Effect |
|---|---|
| `pc_list` | Connected computers, their OS and the synced folder |
| `pc_exec` | Runs a command on a computer; dangerous commands wait for your approval in **Needs you** |
| `pc_sync` | Syncs the folder now |

### Workspace sync

`~/mevin-workspace` on the PC (or the folder you set) syncs both ways with `/workspace` in the agent's machine, or
with a subfolder of it. A side that changed wins. A file changed on both sides keeps the PC version, saves the other
as `name.conflict-vm` and posts a note to **Needs you**. Deleted files go to `.mevin-trash/DATE/` instead of
disappearing. Caches (`node_modules`, `.venv`, `.npm`, `.cache`, …) and files over 50 MB are not synced.
Small files travel in archives, so a first sync of thousands of files takes minutes.

## Scripts, MCP clients and other tools

Create a token and send it as `Authorization: Bearer …`:

```sh
mevin token create --name "My script"
```

The token can access the client API and MCP endpoint `POST /mcp`, subject to security-level restrictions. In Maximum, sensitive configuration and approval endpoints are panel-only. Tokens are powerful credentials, not narrowly scoped API keys; revoke unused tokens. See [GigaCode](gigacode.md) and [security](security.md).

# Troubleshooting

Start with `mevin doctor`: it shows the settings file, installed extras, and whether `git`, `gigacode` and `unshare`
are found.

| Problem | Fix |
|---|---|
| `mevin: command not found` | Add `~/.local/bin` to `PATH`, or open a new terminal |
| The panel says "Нужен вход" for a script | Send `Authorization: Bearer <token>`; tokens from `mevin token create` must be made on the machine that serves the panel |
| Phone cannot connect | `MEVIN_PUBLIC_URL` must be an address the phone reaches (HTTPS); the code expires after 10 minutes |
| QR code is missing, only a code is shown | Install the `qr` extra |
| Models list is empty | Check the base URL and key in **Settings → Models**; the server must answer `/v1/models` |
| "Model returned an empty answer" | The model gave only reasoning; Mevin asks again and, if needed, compresses the history. Lower the context use if it repeats |
| MCP servers do nothing | Install the `mcp` extra |
| A PC is offline | `systemctl status mevin-pc` on the PC; check that it reaches the panel address |
| A file is not synced | Files over 50 MB and caches are skipped; see [connect.md](connect.md#workspace-sync) |
| The service stops after logout | `loginctl enable-linger $USER` |
| Install script gives 404 | The repository is private: install from a clone |

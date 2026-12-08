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
| Install script gives 404 | Check access, branch and URL; install from an authorized clone |

## Security and skills

| Symptom | What to check |
|---|---|
| Vault will not open | Verify key precedence and restore the original key; restart after rekey. Do not generate a replacement for existing encrypted data. |
| Host command denied | Strict/Maximum block host execution; use the configured VM or a separately authorized machine. Do not bypass the policy. |
| Tool denied in Maximum | Inspect **Settings → Policy log**; unknown built-ins need explicit registration. |
| Agent waiting for approval | Open **Needs you** in the web panel and review the exact request. Reject if unsafe; the model cannot grant itself access. |
| Phone cannot edit model/MCP settings | Expected at Maximum; use the web panel. |
| Skill not found | Check `SKILL.md`, UTF-8 encoding and enabled state. |
| Git skill import rejected | Use HTTPS, no inline credentials; check the vault entry's Sites and repository access. Redirects are disabled. |
| Git changed after preview | Preview again and review the new commit before installing. |
| `run_checks` is slow | Inspect stages in V2, use `project_info`, related checks or a smaller timeout. Prep/sync and remote execution may add time. |
| Check ended UNVERIFIED | No completed verification; rerun the missing checks. Do not interpret it as a pass. |

See [skills](skills.md), [security](security.md) and [engineering tools](tools.md).

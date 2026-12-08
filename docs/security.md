# Security

- **Listen locally.** `mevin serve` binds to `127.0.0.1`. Publish it through nginx with HTTPS (see
  [install.md](install.md)); do not expose the plain port.
- **Password and sessions.** The panel uses a password (`MEVIN_ADMIN_PASSWORD`) and a signed cookie
  (`MEVIN_SECRET`). Change the secret to log every session out.
- **Tokens.** Phones, PCs and outside clients each get their own token; the database keeps only hashes. Revoke a
  phone under **Phones**, a PC under **Computers**.
- **Agent shells.** Commands run with `HOME=/workspace` in an isolated machine. `MEVIN_*` and `MIRAGE_*` variables
  (password, secret) are removed from their environment.
- **Sync limits.** A PC can read and write only inside its assigned folder; paths that lead outside it, also through
  symlinks, are refused. Chat ids from phones are checked before any file is touched.
- **Secrets.** Kept encrypted in `vault.enc`; the agent uses them by reference and output is redacted, also in shell
  session logs before they are written. Only the web panel can add, change or delete entries; phone and PC tokens can't.
- **Own vault key.** `mevin vault rekey --key-file /etc/mevin/vault.key` re-encrypts the vault with a key kept outside
  the data folder and separate from `MEVIN_SECRET` (`MEVIN_VAULT_KEY_FILE`, or `MEVIN_VAULT_KEY`).
- **Passwords per site.** A `password` entry is typed into a page only when the page's domain is in its **Sites**
  field (subdomains included); otherwise `browser_type` refuses.
- **Bots.** A bot uses only the entries given to it, in every tool: shell, shell sessions, SSH, browser, GitHub.
- **Usage log.** Every use of a secret (entry, purpose, who) goes to `vault_audit.jsonl` without the value;
  **Vault → Log** in the panel.
- **Commands outside the VM.** Agent commands run in the VM. A command on the server itself (`vm=false`) waits for
  your **Run** in the inbox unless **Settings → Commands on the server outside the VM** is on; secrets are never
  given to such commands.
- **Security level.** **Settings → Security level → Enhanced**: no commands outside the VM at all, every SSH command
  needs your approval, a secret given to a bot is not available to the main agent or other bots, and the vault list
  is visible only in the web panel; `blueprint_apply` and `run_checks` do not run on the host. Only the panel can
  change the level (`MEVIN_SECURITY` can raise it, never lower it).
- **Maximum level.** Everything from Enhanced, plus the Policy Engine (`mevin/policy.py`): every agent tool call gets
  ALLOW / ASK / DENY before it runs. A tool not listed in the policy (`KNOWN`) is denied; MCP tools are allowed, since
  at this level only the panel adds MCP servers. Each decision goes to `policy_audit.jsonl` (**Settings → Policy
  log**); every record carries the hash of the previous one, and the log view shows whether the chain is intact. The
  chain shows edits made by anything other than Mevin itself; to anchor it, keep a copy of the last hash elsewhere.
  ASK (installing or saving a skill, `ssh_upload`, secrets in a command's environment) creates an inbox item and the
  agent waits; an approval runs exactly the shown call once, for that agent, within 30 minutes. A sub-agent cannot wait
  for approval and is refused instead. A sub-agent of a bot runs with the same bot's rights only.
  Every tool result is redacted of vault values. Passwords are typed only on HTTPS pages, when the field's frame and
  its form's target are allowed sites too. Phone and PC tokens cannot read or change model keys, providers, agent
  profiles, MCP servers or bot secret access, and cannot answer approvals: only the web panel can.
- **Approvals.** Dangerous PC and SSH commands need your approval; the model cannot approve them itself.
- **Back up** the data folder, and keep `vault.key` and `mevin.env` private (`chmod 600`).

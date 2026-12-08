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
  is visible only in the web panel. Only the panel can change the level.
- **Approvals.** Dangerous PC and SSH commands need your approval; the model cannot approve them itself.
- **Back up** the data folder, and keep `vault.key` and `mevin.env` private (`chmod 600`).

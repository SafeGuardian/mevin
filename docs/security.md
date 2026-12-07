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
- **Secrets.** Kept encrypted in `vault.enc`; the agent uses them by reference and output is redacted.
- **Approvals.** Dangerous PC commands need your approval; the model cannot approve them itself.
- **Back up** the data folder, and keep `vault.key` and `mevin.env` private (`chmod 600`).

# Security & secrets

[← Documentation](../README.md#documentation) · [User guide](usage.md) · [Configuration](configuration.md)

Mevin runs tools and code on your behalf. Treat its server, connected computers, model endpoints and MCP servers as privileged infrastructure. Start with a non-production workspace and use dedicated, least-privilege credentials.

## Security levels

Open **Settings → Security level**, select the level and save.

| Control | Standard | Strict (Enhanced) | Maximum |
|---|---|---|---|
| Direct host shell | Approval by default; optional hostShell | Denied | Denied |
| Host build/test fallback and blueprint execution | Available | Denied | Denied |
| SSH commands | Detected dangerous commands require approval | All SSH commands require approval | All SSH commands require approval |
| Vault list via device token | Available | Denied | Denied |
| Central tool policy / unknown built-in tools | — | — | Allowlist; unknown built-ins denied |
| Shell secret injection, skill installation/saving, playbook saving, SSH upload | Tool-specific rules | Tool-specific rules | Explicit approval |
| Browser secret destination | Domain check | Domain check | HTTPS, frame and resolved form target |
| Provider/MCP configuration and approvals via device tokens | Trusted clients | Trusted clients | Restricted in panel/API and sync paths |
| Policy audit | — | — | Hash chain and verification |

`MEVIN_SECURITY=maximum` sets a minimum level: the environment can raise but not lower the panel setting. Do not enable hostShell for untrusted agents. In Standard, enabling it can give commands access to the service user's data, including vault-related files; do not assume secret injection is isolated there.

## Vault

The optional `vault` extra uses authenticated Fernet encryption for `vault.enc` with a key derived using HKDF-SHA256. Secrets are referenced by name; normal listing does not expose their values. Add SSH credentials, passwords or tokens in **Vault**. Use **Sites** to list approved domains for browser use or authenticated Git skill imports; matching subdomains are accepted. Prefer narrowly scoped accounts.

The key is selected in this order:

1. `MEVIN_VAULT_KEY`.
2. `MEVIN_VAULT_KEY_FILE`.
3. Legacy `MEVIN_SECRET` / `MIRAGE_SECRET`, or `vault.key` beside the vault.

### Move to an independent key

Back up the encrypted vault, current key and environment file. Stop the service or otherwise ensure no concurrent vault writes. Run as the service owner (choose a writable path outside the data directory):

```sh
mevin vault rekey --key-file ~/.config/mevin/vault.key
```

Restart Mevin using your deployment's normal procedure so it reads the new environment. Confirm the vault opens before retiring any old backup. Keep the key file private (0600) and separately backed up. If the key is missing, Mevin will not silently create a replacement for an existing vault. Restore the original key; a wrong key is not a password reset.

**Vault → Log** shows recorded secret uses in `vault_audit.jsonl`. Redaction reduces accidental disclosure but cannot prevent arbitrary code from transmitting a secret it receives.

## Maximum policy and approvals

```mermaid
flowchart TD
    A["Agent tool call"] --> P{"Policy Engine"}
    P -->|ALLOW| E["Execute"]
    P -->|ASK| H["Needs you"]
    P -->|DENY| X["Blocked"]
    H -->|Approve| G["One-time grant"]
    G --> E
    H -->|Reject| X
    P --> L["Policy audit"]
```

The Policy Engine checks calls in the main agent dispatcher. Unknown built-in tool names are denied; configured MCP tools are allowed by the policy, so only connect trusted MCP servers. ASK pauses the main agent and creates an inbox request. Approval stores the shown arguments for one execution of that tool in the same chat and agent profile, with a 30-minute grant lifetime and a policy-version key. The agent must call the tool again; sub-agents cannot wait for this approval. A profiled parent delegates with its own profile in Maximum.

Review the full request, its destination and side effects before approval. An approval is not a general permission to execute other actions. The audit is a policy-decision log, not proof that the action succeeded.

**Settings → Policy log** shows decisions and chain verification. The JSONL records contain a previous-record hash; external anchoring of the last hash is needed to detect a fully rewritten or truncated chain. Keep an independent copy if audit integrity matters. The log is not immutable.

## Deployment checklist

- Bind locally and publish through HTTPS with a reverse proxy; see [installation](install.md).
- Use a strong panel password and protect `MEVIN_SECRET` (changing it invalidates existing panel sessions).
- Revoke unused phone, PC and script tokens. Device pairing is not a multi-tenant isolation boundary.
- Keep model and MCP endpoints authorized for the data processed. Do not send corporate material to unapproved services.
- Assign explicit bot secret/MCP lists; do not leave a legacy profile unrestricted. Protect remote accounts and restrict their filesystem and network privileges.
- Inspect skills, playbooks, dependencies and build/test scripts before running them. Imported text is untrusted content, not authority to expand permissions.
- Back up data and keys; protect logs and configuration as sensitive data.

## Security boundaries and limitations

Maximum hardens the tool dispatcher but does not create a separate OS identity for the vault or a full network sandbox. It does not establish a comprehensive per-tool RBAC system for every API route, or guarantee that arbitrary code, remote execution, browser JavaScript or trusted MCP tools cannot disclose data. Browser destination checks are not a complete browser data-loss-prevention system. Hash chaining is not tamper-proof storage. Some settings and older integrations have different trust assumptions; do not expose powerful clients or untrusted code to production secrets without additional isolation and testing.

See [connected devices](connect.md), [skills](skills.md) and [troubleshooting](troubleshooting.md).

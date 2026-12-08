# GigaCode CLI

Mevin supports two integration directions: GigaCode as an MCP client and GigaCode CLI as a model provider. Behavior depends on the installed CLI version, provider and authorized configuration; validate with a small test before relying on long autonomous runs.

## GigaCode calls Mevin

On the machine where GigaCode runs:

```sh
mevin gigacode connect --url https://mevin.example.com
```

It creates a token and adds Mevin to `~/.gigacode/settings.json` (`--scope project` writes `.gigacode/settings.json`
in the current folder; `--print` only shows the JSON). If Mevin's data is on another machine, create the token there
with `mevin token create --name GigaCode` and pass it with `--token`. The entry it writes:

```json
{
  "mcpServers": {
    "mevin": {
      "httpUrl": "https://mevin.example.com/mcp",
      "headers": { "Authorization": "Bearer <token>" },
      "timeout": 900000
    }
  }
}
```

GigaCode then has these tools:

| Tool | Effect |
|---|---|
| `mevin_run` | Gives Mevin a task in a new chat and waits for the answer |
| `mevin_send` | Sends a message to an existing chat |
| `mevin_chat` | Reads a chat |
| `mevin_chats` | Lists chats |
| `mevin_stop` | Stops a running chat |

## Mevin uses GigaCode's models

Install GigaCode CLI and sign in to it on the Mevin server. Then add a provider of type **GigaCode CLI** in
**Settings → Models**. Leave **Command** empty to find `gigacode` in `GIGACODE_CMD`, `~/.gigacode/bin/gigacode` or the
`PATH`, or enter the full path.

For each step Mevin runs `gigacode --output-format json --approval-mode plan`, passes the conversation and Mevin's
tool list in the prompt, and reads the JSON or JSONL answer. The adapter requests `plan` mode and describes Mevin's tools; actions are intended to go through Mevin. This is not a guarantee that every CLI version or custom bridge disables its own internal tools. Verify the execution boundary in your environment.

GigaCode has no public model API, so Mevin does not call Sber's servers directly.

## Custom OpenAI-compatible bridge

If an authorized bridge exposes GigaCode through `/v1/chat/completions`, add it as an OpenAI-compatible provider. Prefer structured tool calls; Mevin also attempts to recover recognizable JSON tool calls from text, including fenced JSON. Keep the bridge's own tool execution disabled where supported and authorized, separate concurrent sessions, and validate tool-call arguments. Test a read-only operation before enabling file changes.

Do not modify corporate configuration without permission or send corporate data to an unapproved endpoint. Maximum security governs Mevin's own tool execution, not tools executed independently by GigaCode.

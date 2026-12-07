# GigaCode CLI

Mevin and GigaCode CLI work together in both directions. Both were built from GigaCode's public documentation and
have not yet been run against a real `gigacode` binary.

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
tool list in the prompt, and reads the JSON or JSONL answer. GigaCode does not change files itself (`plan` mode);
actions go through Mevin's tools, as with any other model.

GigaCode has no public model API, so Mevin does not call Sber's servers directly.

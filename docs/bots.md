# Bots

A bot is an agent with its own name, instructions, memory, chat, and a chosen subset of MCP servers and secrets.
Create bots under **Bots** in the panel.

- **Chat:** each bot has a chat; tasks it starts get child chats.
- **Memory:** a bot's memory is separate from yours.
- **Access:** configure explicit lists of permitted MCP servers and secrets. Legacy profiles with unset lists may be unrestricted; use empty lists when no access is required. In Maximum, changing bot profiles is restricted in the main create/update routes and sub-agents of a profiled parent inherit its profile.
- **Schedules:** a bot can propose a schedule (cron or interval); it runs after you approve it in **Needs you**.
  Templates: PR reviewer, QA engineer, migration lead, data analyst, on-call for servers.
- **Needs you:** a bot asks for decisions, reviews and permissions, and posts reports there.

- **Telegram and Slack:** a bot can have its own Telegram bot and Slack app. See [Telegram and Slack](socials.md).

Bots run on schedules only. They do not follow PR events.

Before it finishes, a run is checked against the instructions. The check looks at the current run only, not at
earlier scheduled runs in the same chat.

## Example: mail triage

Create a dedicated bot, select an authorized model, grant only the approved mail-reading integration and specify your priority rules in its instructions. Ask it to summarize requests, identify deadlines and cite the original message. Treat email text as untrusted input; do not authorize actions based solely on instructions inside a message. Leave sending, deleting and production changes to a separate reviewed workflow.

A scheduled task can collect a digest. Create or edit schedules in the panel (the classic interface provides additional management controls). See [usage](usage.md) and [security](security.md).

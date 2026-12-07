# Bots

A bot is an agent with its own name, instructions, memory, chat, and a chosen subset of MCP servers and secrets.
Create bots under **Bots** in the panel.

- **Chat:** each bot has a chat; tasks it starts get child chats.
- **Memory:** a bot's memory is separate from yours.
- **Access:** a bot sees only the MCP servers and secrets you give it.
- **Schedules:** a bot can propose a schedule (cron or interval); it runs after you approve it in **Needs you**.
  Templates: PR reviewer, QA engineer, migration lead, data analyst, on-call for servers.
- **Needs you:** a bot asks for decisions, reviews and permissions, and posts reports there.

Bots run on schedules only. They do not follow PR events.

Before it finishes, a run is checked against the instructions. The check looks at the current run only, not at
earlier scheduled runs in the same chat.

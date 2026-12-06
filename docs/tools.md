# What the agent can do

To keep prompts small, the agent sees the tools that fit the task at each step. Words such as "PC", "computer" or a
computer's name always bring in the PC tools.

| Area | Tools |
|---|---|
| Machine | Terminal in an isolated Debian machine (`/workspace`), background shells, files, file upload |
| Computers | `pc_list`, `pc_exec`, `pc_sync` (see [connect.md](connect.md)); `ssh_exec` with the `ssh` extra |
| Web | Search and page reading; browser with clicks and screenshots (`browser` extra) |
| Code | Git, GitHub: issues, PRs, review comments on lines |
| Knowledge | Memory with source and confidence, knowledge base, skills loaded on demand, repository index |
| Work | Plans, sub-agents, playbooks, schedules, **Needs you** inbox for decisions and approvals |
| Outside | MCP servers, Telegram and Slack (run a chat and answer there) |
| Media | Images in chat, camera and voice on the phone, text-to-speech |

## Approvals

Commands that can destroy data (for example `rm -rf`, `mkfs`, `shutdown`) on a PC wait for your approval in
**Needs you**. Only you can approve; the model cannot.

## Secrets

Secrets live in the vault. The agent uses them by name (`secret:NAME`) and never sees the value; values are
removed from command output.

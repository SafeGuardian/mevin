# User guide

[← Documentation](../README.md#documentation) · [Installation](install.md) · [Security](security.md)

Mevin is a self-hosted agent runtime: the model reasons, while Mevin manages the task, tools, context, approvals and results. Choose a model, give it a goal, and inspect its actions rather than treating a final message as proof.

## 1. First run

1. Install and start Mevin using the [installation guide](install.md).
2. Open the web panel (normally http://127.0.0.1:8031 on the server) and sign in.
3. In the first-run wizard or Settings, configure the model endpoint, key and model. Check the connection.
4. Choose a security level and connect only the devices/integrations you need.
5. Start with a read-only task, then a small project or test workspace.

## 2. A normal development task

```text
Work in workspace/my-app.
Inspect the repository and explain the current architecture.
Fix the failing tests without changing public API behavior.
Run targeted checks, then the full suite.
Report changed files, test results and anything not verified.
```

Use the **Code Engine** to inspect symbols and definitions without reading the whole project. Enable subagents for independent tasks; specify the repository to give each a separate worktree. Review the final diff and test verdict before accepting changes.

| Verdict | Meaning |
|---|---|
| PASSED | Applicable checks or verifier accepted the result |
| FAILED | A failure was found; investigation or correction is required |
| UNVERIFIED | A check could not establish the result; do not treat it as passed |

The V2 checks card displays individual stages and local output. Use `project_info` to see detected commands, and `run_checks` for execution. A smaller time budget or related checks is useful during iteration; finish with full verification. See [tools](tools.md).

## 3. Work with your computers

Pair a PC in **Settings → Computers**, run the generated command on that machine, and choose a dedicated synced folder. In a task, name the exact machine and project. Check where the agent is executing before authorizing a command. Remote builds/tests can execute repository code with the remote account's permissions. See [connect](connect.md).

## 4. Add reusable knowledge

Store durable preferences and project notes in Knowledge, and procedures in skills or playbooks. Skills are loaded on demand, reducing unnecessary prompt size. Import a local ZIP or an approved Git store in **Skills**, or create a Markdown skill. See [skills](skills.md).

## 5. Personal automation

Create a bot in **Bots**, choose its model and instructions, and grant only the MCP servers and secret entries needed for its work. A mail triage bot, for example, can summarize incoming requests, propose priorities and extract deadlines using an approved connector. Use schedules for recurring digests. Review proposed automations and permissions in **Needs you**.

Use the classic panel for schedule management features not exposed in V2. See [bots](bots.md).

## 6. Approvals and security

Choose Standard, Strict or Maximum in Settings. Maximum adds a central policy check, one-time grants and an audit log. When the agent asks for approval, open **Needs you** in the panel, inspect the complete request and approve only the intended action. If rejected, the agent must not work around the restriction.

Use a separate vault key, trusted endpoints and least-privilege accounts. Do not expose production secrets to untrusted agents or builds. See [security](security.md).

## 7. When something goes wrong

If the model stalls, inspect the current step, tool result and context budget. If a check is unfinished, resume or rerun it; do not mark the task successful merely because the model wrote a report. Use `mevin doctor` for missing dependencies.

[Models](models.md) · [Configuration](configuration.md) · [Troubleshooting](troubleshooting.md)

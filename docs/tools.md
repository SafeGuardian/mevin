# What the agent can do

To keep prompts small, the agent sees the tools that fit the task at each step. Words such as "PC", "computer" or a
computer's name always bring in the PC tools.

| Area | Tools |
|---|---|
| Machine | Terminal in an isolated Debian machine (`/workspace`), background shells, files, file upload |
| Computers | `pc_list`, `pc_exec`, `pc_sync` (see [connect.md](connect.md)); `ssh_exec` with the `ssh` extra |
| Web | Search and page reading; browser with clicks and screenshots (`browser` extra) |
| Code | Git, GitHub: issues, PRs, review comments on lines; Code Engine (below) |
| Knowledge | Memory with source and confidence, knowledge base, skills loaded on demand, repository index |
| Work | Plans, sub-agents, playbooks, schedules, **Needs you** inbox for decisions and approvals |
| Outside | MCP servers, Telegram and Slack (run a chat and answer there) |
| Media | Images in chat, camera and voice on the phone, text-to-speech |

## Approvals

Detected dangerous PC and SSH commands wait in **Needs you**. Strict and Maximum require approval for every SSH command; Maximum adds a central tool policy for actions such as skill installation and shell secret injection. Review [security levels and approvals](security.md#maximum-policy-and-approvals).

## Secrets

Secrets live in the vault and can be referenced by name. Output redaction reduces accidental exposure; an authorized shell process can still receive secret values in its environment. In Maximum, that injection requires approval. See [security](security.md).

## Code Engine

All of these work on a project on this server and on a PC (`machine=`, through the PC's synced workspace).

| Tool | What it does |
|---|---|
| `code_symbols` | Classes, functions and methods of a file or folder |
| `code_def` | The code of a definition by name (`Engine.run`); with `file=` and `line=`, where that call leads |
| `code_refs` | Where a symbol is used. With a language server it is exact, by types; without one it matches the name |
| `code_deps` | Which file imports which |
| `code_diagnostics` | Type errors from the language server, without a build |
| `apply_patch` | A unified diff over several files: all or nothing, conflicts checked, rolled back if the syntax breaks |
| `project_info` | Languages and the build, lint and test commands of the project |
| `run_checks` | Build, lint and tests with a structured result: exit code, passed and failed tests, `file:line` errors |

| Tool | What it does |
|---|---|
| `workspace_list` | Sub-agent branches (`mevin/…`) of a repo and what is in them |
| `workspace_merge` | Merges sub-agent branches one by one (`--no-ff`) and runs the full checks on the result; a conflict aborts that merge |
| `workspace_drop` | Removes a sub-agent's worktree and branch |

`delegate_task repo=workspace/app` gives the sub-agent its own git worktree under `workspace/.mevin-wt/` on a new
branch `mevin/…`, so sub-agents that run in parallel never edit the same files. When it finishes, its changes are
committed on that branch and the main agent merges them with `workspace_merge`. Git runs inside the server's machine
(VM) when there is one, with hooks off. A sub-agent is jailed in its worktree: file and code tools see only it
(symlinks out are refused), its commands run in the VM with that worktree as `/workspace`, the shared Debian read-only and
its own `/tmp`, `/var/tmp` and `HOME`; PC, vault and session tools are off. With `run_checks machine=` it builds and tests
its worktree's synced copy on the PC (detected checks only, no `command=`). A change is committed only when the sub-agent
finished with PASSED, or UNVERIFIED with no code changed after its last full check. `workspace_merge` keeps the merge only
when the integration check is PASSED: a conflict, FAILED, UNVERIFIED or a crash resets the branch to where it was.

### Checks, time budgets and resuming

`run_checks` detects build, lint and test commands, including nested projects. Use `project_info` to inspect the detected commands before executing them. `scope=related` selects tests linked to the changed files when possible; it may fall back to a broader suite. Full checks are important before accepting a result.

| Argument | Meaning |
|---|---|
| `path` | Project path, e.g. `workspace/app` |
| `scope` | `full` or `related` |
| `steps` | Selected stages, e.g. `["lint"]` or `["test"]` |
| `timeout` | Shared execution budget in seconds: default 600, range 10–1800 |
| `resume` | Reuse completed stages of an unfinished run when project fingerprint and command match; default true |
| `machine` | Registered PC for remote checks |
| `command` | Custom check command; subject to execution restrictions |

The budget applies to the command stages, not necessarily every preparatory operation such as synchronization, indexing or fingerprinting. The V2 checks card shows current stages and local output; remote output may arrive only when the remote command returns. Timeout/cancellation kills the local process group, not a guarantee of terminating every detached or remote process. Unfinished checks yield `UNVERIFIED` unless a failure was established. Known pre-existing test failures may be tracked in the regression baseline; incomplete checks do not prove a regression was fixed.

Example: ask the agent to run `run_checks` with `path=workspace/app`, `steps=["test"]`, `scope=related`, `timeout=120`, then run full checks before declaring completion. Review the [user guide](usage.md) for a normal development workflow.

The index uses Tree-sitter with the `code` extra, and Python's own parser and regular expressions without it.
Language servers: `basedpyright` (the `lsp` extra), `typescript-language-server`, `gopls`, `rust-analyzer`, `clangd`,
whichever are on the `PATH`. `MEVIN_LSP=0` turns them off.

## Skills

`skill_search` locates enabled installed skills, `skill_load` loads instructions or an auxiliary file, and `skill_save` creates a Markdown skill. `skill_market_search` and `skill_install` integrate with the configured marketplace. Administrators can import ZIP or Git packages from the panel. Disabled skills cannot be loaded by name. In Maximum, the agent needs approval to install or save a skill. See [skills](skills.md).

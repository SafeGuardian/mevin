# Optional engines (experimental)

[← Documentation](../README.md#documentation) · [Security](security.md)

The V2 **Движки** page configures independent opt-in modules. All modules default to disabled. The new API is administrator-only. Disable modules without deleting their stored data. The operations database is created on first use; enabling modules does not migrate old memory or chats.

| Module | Implemented scope |
|---|---|
| tasks | Persistent obligations, P0–P3, status, due date, source; agent tools scoped to its profile |
| events | Explicit administrator event publication with a stable unique ID |
| workflows | Flat conditional workflows with record steps and an optional final dispatch of an existing enabled schedule |
| artifacts | Admin capture/download/delete of selected regular workspace files with SHA-256 integrity |
| inspector | Last actual tool registration snapshot by chat, with profile/maximum eligibility |
| observability | Aggregate tool handler status, counts and elapsed time (not a success verifier) |
| permissions | Explicit per-profile tool allowlist in the agent dispatcher, default deny when enabled |
| providers | Configured HTTP endpoint concurrency and daily runner-call quota |
| data_policy | Explicit HTTP(S) model base URL allowlist, no CLI or proxy in guarded calls |
| benchmark | Three fixed synthetic exact-answer cases, no repository or private data |
| memory | Scoped sourced notes, confidence, expiry and keyword retrieval; not semantic embeddings |
| backup | Local offline backup/restore and metadata export |

## Configuration

Use the checkboxes in the panel. Advanced JSON example for the config endpoint:

~~~json
{
  "modules": {"tasks":true,"memory":true,"inspector":true,"permissions":true,"data_policy":true},
  "permissions": {"main":["task_record","task_records","memory_record","memory_search","fs_read"],"bot-id":["task_record","task_records"]},
  "endpoints":["http://127.0.0.1:8080/v1"],
  "providerLimits":{}
}
~~~

Do not enable permissions until the intended tool sets are entered. Delegation and cross-profile automation tools are blocked when this experimental allowlist is enabled. It is not OS-level RBAC or tenant isolation. The endpoint policy is not a firewall; browser, shell, PC and MCP calls are outside the model endpoint guard. The provider quota counts guarded model-call attempts, not billable tokens or internal protocol retries. The benchmark makes real HTTP model calls when explicitly started; use a local endpoint if cost matters.

## Events and workflows

Enable events and workflows; enable tasks if the workflow records obligations. Configure an enabled workflow with an exact event kind and optional flat equality condition, for example:

~~~json
{
  "title":"Mail review",
  "event":"mail.received",
  "condition":{"field":"urgent","equals":true},
  "enabled":true,
  "steps":[{"type":"record","title":"Review urgent mail","priority":"P1"}]
}
~~~

Publish an event with a unique id and small flat data object via the panel or administrator API. Payload data is not interpolated into prompts or commands. An optional final step {"type":"dispatch","task":"schedule-id"} dispatches the reviewed prompt of a preconfigured enabled schedule in a fresh session; changes to its prompt, assigned profile ID, title or chat binding invalidate the saved workflow. Device tokens cannot create, edit or delete schedules while workflows are enabled. Profile configuration and the agent's other resources remain administrator-managed trust assumptions. A maximum of ten matching workflows is processed per event, and new dispatch is refused when eight chats are already running. Dispatch is not evidence that the agent succeeded. Duplicate event IDs do not launch the workflow again. Interrupted or uncertain dispatches require operator reconciliation. There are no external signed webhooks, file watchers, automatic mail connectors, arbitrary DAGs or exactly-once guarantees in this version.

## Artifacts and memory

Capture a workspace-relative file from the panel, then download it at GET /api/ops/artifacts/{id}. No symlinks, hidden paths or hard-linked source files; regular supported files only, 20 MiB per artifact, 200 MiB store quota. Downloads are attachments, not executable previews. Artifact contents may still contain confidential data; review before sharing. Delete using the corresponding DELETE endpoint.

The optional task and memory tools use profile IDs supplied by the runtime. Notes include a stable source and optional expiry; retrieval is keyword-based and returns up to 20 scoped notes. Admin can list/delete notes. Legacy knowledge/memory remains unchanged. Model-created records are untrusted and do not confer permission.

## Backup

Stop Mevin cleanly before using the local CLI. The backup module must be enabled for creation. Archive files contain sensitive settings and chat data, and are not encrypted.

~~~sh
mevin backup create --offline --archive /secure/mevin-backup.zip
mevin backup restore --offline --archive /secure/mevin-backup.zip --target /secure/mevin-restored
~~~

By default the archive includes selected configuration, SQLite databases (nonempty WAL is rejected), encrypted vault, knowledge, chats, files and registered artifact files. It excludes the vault key, environment file, VM and workspace (use --workspace to include ordinary workspace files, with no symlinks). It is not a byte-for-byte server image; keep original key material and environment separately. Restore creates a new directory, never replaces an existing one; archive paths and content digests are validated. File executable bits are not preserved. A .restore-incomplete marker means the restored directory must not be used. Only restore trusted archives: digests are integrity checks, not signatures. Metadata export in the panel is not a complete backup.

## API quick reference

All routes start with /api/ops and require a panel administrator session. Disabled module routes reject use.

| Method | Route |
|---|---|
| GET / PUT | /config |
| GET | /records/{kind} |
| PUT / DELETE | /tasks/{id} |
| PUT / DELETE | /workflows/{id} |
| POST | /events |
| POST | /artifacts |
| GET / DELETE | /artifacts/{id} |
| DELETE | /memory/{id} |
| GET | /inspector, /metrics, /snapshot |
| POST | /benchmark |

Use "new" for creation of tasks and workflows. Record kinds: task, event, workflow, workflow_run, artifact, memory, benchmark. The basic panel provides module configuration, creation and JSON views; richer record editors and visual workflow designer are future work.

## Security review and unfinished work

These engines reduce default capability and avoid arbitrary workflow code execution. They do not address every pre-existing security boundary. A compromised server user can still read process-accessible data. Profile tool permissions do not prevent arbitrary code within an allowed shell or trusted MCP integration. Existing clients, chat history and scheduled jobs still require independent review. The inspector represents registered tools, not live authorization for every argument; its snapshot can be stale. The database is local, unencrypted, and bounded by record counts; protect it like the rest of the data directory.

Not implemented here: isolated Vault Service, native remote workspace isolation, embedding-based memory, event source adapters, resumable DAGs and full coding benchmark suites. Run negative tests and integration tests before merging this experimental branch.

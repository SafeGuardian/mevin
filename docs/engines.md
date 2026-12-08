# Optional engines

[← Documentation](../README.md#documentation) · [Security](security.md)

Open **Движки** in V2. Every new module is disabled by default. No operations database is created until a module needs storage. Enable only the modules needed for your deployment; configuration changes require a panel administrator.

| Module | Scope |
|---|---|
| tasks | Personal and agent task boards, P0–P3, proposals, projects, subtasks, checklist, timers, daily plan, reminders and statistics |
| events | Durable administrator events and narrowly scoped external publishers |
| workflows | Persisted dependency graph (DAG), record/dispatch/approval nodes, restart handling |
| artifacts | Register workspace files, list, download, delete, SHA-256 |
| inspector | Registered/unregistered tools and profile-policy eligibility |
| observability | Aggregate tool count/status/duration; no stored arguments or output |
| permissions | Explicit per-profile allowlist, deny by default when enabled |
| providers | HTTP endpoint concurrency and daily physical request-attempt quota |
| data_policy | Exact HTTP(S) model base URL allowlist, no CLI or proxies in guarded calls |
| benchmark | Fixed synthetic code reasoning, structured output and tool-call tests |
| memory | Profile-scoped notes, source, confidence, expiry, local BM25/trigram retrieval |
| backup | Local offline backup/restore and metadata export |

## Configuration and security

Use the configuration section in the V2 panel. Example:

~~~json
{
  "modules": {"tasks":true,"memory":true,"inspector":true,"permissions":true,"data_policy":true},
  "permissions": {"main":["task_record","task_records","task_update","memory_record","memory_search","fs_read"],"bot-id":["task_record","task_records"]},
  "endpoints":["http://127.0.0.1:8080/v1"],
  "providerLimits":{}
}
~~~

**Permissions mode deliberately rejects ordinary device tokens:** legacy device tokens have no per-profile identity. Use the web panel when this module is enabled. Do not enable it without configuring allowed tools. Cross-profile delegation and automation tools are blocked in this mode. Workflow mode also prevents agent and device changes to schedules. The control plane is protected when permissions, providers, model policy or workflows are enabled.

The model policy covers the runtime's main, fallback, planner, critic and other in-context model calls. Provider quotas count physical HTTP chat request attempts, including protocol retries; they are not billing limits and do not count all model metadata discovery requests. Concurrency is per configured endpoint within one Mevin process. Existing requests cannot be revoked after transmission. Do not run multiple workers against the same data directory expecting distributed rate limits.

## Events and workflow

Enable events and workflows; enable tasks for record nodes. Use the editor to define a workflow with up to 20 nodes. Node IDs are unique and dependencies must be acyclic. If omitted, dependencies default to the previous step. For example:

~~~json
{
  "title":"Mail review",
  "event":"mail.received",
  "source":"admin",
  "condition":{"field":"urgent","equals":true},
  "enabled":true,
  "steps":[
    {"id":"review","type":"approval","title":"Review incoming alert","after":[]},
    {"id":"record","type":"record","title":"Review urgent mail","priority":"P1","after":["review"]}
  ]
}
~~~

Publish a unique event ID with a small flat data object. Event acceptance and run planning are one database transaction. The graph is persisted; safe record nodes are idempotent. Dispatch nodes start the reviewed prompt of an existing enabled schedule in a fresh session, without event interpolation or macro expansion. Set requireVerified to true to require the runtime critic's PASSED verdict. A normal completion is not independent proof of success; use an approval node before important downstream actions.

Schedule edits invalidate the reviewed definition. A failed or uncertain node blocks downstream execution. A restart never automatically replays an uncertain agent dispatch: the run becomes unverified. Cancellation stops future workflow steps, not necessarily an already running agent or remote process; inspect the chat separately. Pending approval and queued record nodes can survive a restart. There are no exactly-once guarantees for external side effects.

### External publishers

Create a source in **Источники** with explicit event types and minute/day limits. Its random bearer token is shown once; only a hash is stored. Use HTTPS and keep the token private. Publish via POST /api/ops/ingress/{sourceId}, Authorization: Bearer token, with a JSON body:

~~~json
{"id":"unique-message-id","kind":"mail.received","timestamp":1796756400000,"data":{"urgent":true}}
~~~

Use the actual current Unix timestamp in milliseconds. The replay window is five minutes. IDs are scoped to the publisher and conflicts are rejected. A source can trigger only workflows explicitly bound to its ID; administrator workflows do not match external publishers. Revoke the source to block new requests. The publisher cannot read chats, tools, workflows or administrative records. Mail/GitHub/monitoring-specific connectors are not bundled; an authorized external publisher can use this generic endpoint.

## Artifacts, tasks and memory

Register a workspace-relative file using the panel or artifact_capture. Download through the admin UI. Hidden paths, symlinks, hard-linked source files and unsupported types are rejected; limits are 20 MiB per file and 200 MiB total. A subagent registers files in its own workspace. Download attachments are integrity-checked, not executable previews. Review confidential files before sharing.

Task tools are task_record, task_records, task_update for agent-owned tasks; task_propose submits personal tasks for user review. Source identity deduplicates records within a profile. See [Task Registry](task-registry.md). Task and memory lists do not grant permission to perform any action. Memory retrieval ranks local text with BM25 and character trigrams; no embeddings or external data transfer. Expired notes are excluded from retrieval, not deleted. Legacy memory is unchanged.

## Benchmark and telemetry

The quick suite uses four fixed cases; standard uses seven, including synthetic code trace, bug localization, patch reasoning, JSON output and a tool call. Model output is never executed as code and the synthetic tool is not dispatched. Results include individual verdicts, elapsed time, token usage and available model timings. The tests are a reproducible smoke benchmark, not a substitute for an end-to-end coding evaluation. Only one benchmark runs at a time. Every call may cost money if you choose a paid model.

## Offline backup

Stop Mevin cleanly first. Backup creation requires the backup module enabled. The archive contains sensitive settings and chat data and is NOT encrypted.

~~~sh
mevin backup create --offline --archive /secure/mevin-backup.zip
mevin backup restore --offline --archive /secure/mevin-backup.zip --target /secure/mevin-restored
~~~

Selected configuration, SQLite databases, encrypted vault, knowledge, chats, files and artifacts are included. Nonempty SQLite WAL files are rejected. Vault key, environment, VM and workspace are excluded by default; use --workspace for ordinary workspace files. Symlinks are not copied; hard-linked files are rejected. Owner-executable files are restored with mode 0700; other files with 0600. Keep the original vault key separately. Restore never overwrites a destination; a .restore-incomplete marker means it must not be used. Only restore trusted archives; digests are not signatures. Rotate restored device and event-source credentials before exposing a clone. The metadata export is not a complete backup.

## API

Except for scoped ingress, all /api/ops routes require a panel administrator. Disabled modules reject use.

| Method | Route |
|---|---|
| GET / PUT | /config |
| GET | /records/{kind} (q, state, priority, owner, limit, offset) |
| PUT / DELETE | /tasks/{id}, /workflows/{id} |
| GET / POST | /sources |
| DELETE | /sources/{id} |
| POST | /events, /ingress/{sourceId} |
| POST | /runs/{id}/nodes/{nodeId}/decision, /runs/{id}/cancel |
| POST | /artifacts |
| GET / DELETE | /artifacts/{id} |
| DELETE | /memory/{id} |
| GET | /inspector, /metrics, /providers, /snapshot |
| POST | /benchmark |

Use new for creation of a task or workflow. Record kinds are task, event, workflow, workflow_run, artifact, memory, benchmark. Storage is bounded; hitting a record limit rejects new entries. Plan retention before high-volume ingestion.

## Boundaries and future work

This is an opt-in single-user runtime, not an OS or tenant isolation boundary. An allowed shell or trusted MCP tool can execute arbitrary code; the endpoint allowlist is not a network firewall. Inspector eligibility is a snapshot, not a grant for arbitrary arguments. The database is local and unencrypted. Protect the data directory, back up offline, review sources and agent profiles, and run the CI/security tests before deployment.

Independent Vault Service, native remote workspace isolation, full egress firewall, semantic embedding retrieval, connector-specific adapters, long-term retention and sandboxed end-to-end coding benchmarks remain separate work. The core modules do not depend on these unfinished features.

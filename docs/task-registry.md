# Task Registry

Enable the existing tasks module in **Движки**. Open **Мои задачи**. No second database or new engine is required; legacy admin-owned tasks are personal, legacy profile-owned tasks are agent tasks.

- Kanban supports drag-and-drop and an accessible status selector, including in_progress. The project list groups by project name. Both are paginated.
- Personal tasks and agent tasks are separate views. The personal proposal queue uses proposed; accept or reject a proposal explicitly.
- Each task can have a due date, plan date, priority, project, description, source and parent. A checklist supports 40 entries. Parent cycles are rejected; move/delete children before deleting a parent.
- The personal timer persists across reloads and restarts until stopped. Completed/cancelled tasks stop the timer. Manual time correction and estimates are in minutes. Multiple running timers are possible; totals are summed task time, not a unique measure of wall-clock productivity.
- The daily plan includes planned tasks, P0 and due/overdue tasks. It is a deterministic recommendation, not an automatic rescheduling operation. The date uses the browser calendar. Seven-day completion statistics group by UTC; total recorded time is lifetime.
- Set a reminder date/time in the editor. The server checks it every scheduler tick and adds a deduplicated item to **Нужно вам**. No LLM request, external message, or push notification is required. Delivery requires the service running; overdue reminders are delivered on restart. Cancelled/completed/rejected/proposed tasks are excluded.
- Each task stores its last 40 change summaries (actor, time, changed fields and state). This is not an immutable audit log or full historical snapshots. Concurrent edits use revision checks; refresh on conflict.

## Agent tools

Use task_record/task_records/task_update for the agent's own obligations. Use task_propose with a stable source ID, title, details, due date, project, priority and estimated minutes to suggest a task for the person. An agent cannot mark an accepted personal task done or overwrite it. Agents do not have a tool to list private personal tasks. If Permission Engine is enabled, add task_propose explicitly to the intended profile's allowlist. For email triage use the message ID plus obligation identifier as the stable source.

## API

All routes require the existing panel administrator authorization. Existing record endpoints remain supported.

- GET /api/ops/records/task: scope, project, state, priority, q, planned, today, limit, offset
- GET /api/ops/task-dashboard?today=YYYY-MM-DD&scope=user
- GET /api/ops/tasks/{id}
- PUT /api/ops/tasks/new or /api/ops/tasks/{id} (revision recommended for updates)
- POST /api/ops/tasks/{id}/decision with accept and revision
- POST /api/ops/tasks/{id}/timer with start and revision
- DELETE /api/ops/tasks/{id}

Storage remains bounded by the operations record limit. Task contents may contain private information; restrict the service data directory. Reminders are visible to authorized inbox clients. The registry is a single-user tool, not an independent multi-tenant work management service.

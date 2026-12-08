# SQLite rotation (optional)

Enable **Шардирование SQLite** in V2 → Движки. Default disabled. The target is 64 MiB of live allocated pages (1–1024 MiB configurable), not a hard filesystem limit. Before inserting a new independent record, the runtime checks the current database and rotates into a new SQLite file if the estimated live size crosses the target. Existing records are updated in place. WAL and updates may exceed the target.

| Data | Placement |
|---|---|
| Tasks, memory, artifact metadata, benchmark records | Primary until threshold, then rotating operations-shard files |
| Events, workflow definitions/runs, event-source credentials and counters | operations.db (transactional control plane) |
| Device identities, sync revisions, scheduled jobs, inbox, core event feed | mirage.db (unchanged) |
| Symbol index | Existing rebuildable index (unchanged) |
| Chat transcripts | Existing per-chat JSON (not SQLite) |

The catalogue is stored in operations.db. Stable keys are resolved across the primary and registered shards; lists are merged deterministically; uniqueness and record caps apply globally. Turning rotation off does not make existing shards invisible. The first implementation is forward-only: it does not migrate existing data or shrink the original DB. No cross-shard transaction is claimed; event acceptance and workflow planning remain in the primary DB.

Use GET /api/ops/shards or the SQLite panel to inspect live, physical and WAL sizes. Limit: 64 shard files, existing 2,000-record-per-kind limits unchanged. Single writer process only. A missing or invalid registered shard causes a read/write error rather than an empty result. An orphan empty shard from interrupted creation is not automatically adopted. Investigate offline.

The offline backup includes every registered shard and its catalogue, refuses nonempty WALs, missing or unregistered shards and checks shard identity/integrity. Restore validates the set before publishing the destination. Do not downgrade to a version without shard-aware reads until an offline consolidation tool exists.

## Further storage work

Core event feed can be time-partitioned with a global monotonic cursor; sync tombstones and device revocation require retention-aware compaction, not blind table splitting. High-volume workflow history needs a deliberate transactional outbox and archival protocol. A future offline migration/consolidation tool should copy, verify and atomically switch a manifest while the service is stopped. The code index can be partitioned by repository and rebuilt. These are intentionally not included in this first implementation.

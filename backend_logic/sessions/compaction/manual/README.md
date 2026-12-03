# Manual compaction (Source `Runner.compact_session`, runner.py 3332-3629)

Oracle: S19 (`O/.dumps/rewrite2/send-debug/segment19-result-01.json`, sealed). This package and the
turn reuse the same prepare/request, prepare/preparation, `sessions/publish` and `compaction/complete`.

`run` holds the session lock for everything, including after-commit hooks and the `completed` event:
load (unknown session: `SessionNotFoundError`, no event) → request (next id from the backups listing,
clock read once) → preparation (skip returns the `Report` with no write) → adoption on a detached copy,
revision +1 → `manual/publish` (stack top, committed revision, checkpoint admission) → shared frontier
(`checkpointing` before the checkpoint write, `committing` before the state write) → completion
(`compact` record at the cutoff turn, `AfterCommit`, then `completed`). Any publication failure emits
`failed` with the Source's exception type name (never the message), then propagates.

## Declared divergences

1. State write failure: the Source unlinked the checkpoint (S19 cases 5, 7). D retains it, because a
   replacement may already be durable; an unreferenced checkpoint needs explicit reconciliation.
2. After-commit failures: Source `HookRegistry.action` swallowed them and disabled the plugin for the
   boot (S19 case 3, journal `crashed`), then still emitted `completed`. In D that per-plugin isolation
   belongs to the plugin runtime behind the `AfterCommit` port. If the port itself raises, the error
   propagates with a "do not replay" note and no `failed` event, since the compaction is committed.
3. The hook receives a detached copy of the published state. The Source handed the live object: a
   mutation was never saved (S19 case 4) but could reach later consumers.

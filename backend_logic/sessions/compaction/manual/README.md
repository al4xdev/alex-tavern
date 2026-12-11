# Manual compaction (Source `Runner.compact_session`, runner.py 3332-3629)

Oracle: S19 (`O/.dumps/rewrite2/send-debug/segment19-result-01.json`, sealed). This package and the
turn reuse the same prepare/request, prepare/preparation, `sessions/publish` and `compaction/complete`.

`run` holds the session lock for everything, including the `completed` event:
load (unknown session: `SessionNotFoundError`, no event) → request (next id from the backups listing,
clock read once) → preparation (skip returns the `Report` with no write) → adoption on a detached copy,
revision +1 → `manual/publish` (stack top, committed revision, checkpoint admission) → shared frontier
(`checkpointing` before the checkpoint write, `committing` before the state write) → completion
(`compact` record at the cutoff turn, then `completed`). Any publication failure emits
`failed` with the Source's exception type name (never the message), then propagates.

## Declared divergences

1. State write failure: the Source unlinked the checkpoint (S19 cases 5, 7). D retains it, because a
   replacement may already be durable; an unreferenced checkpoint needs explicit reconciliation.
2. The Source `compaction.before_commit`/`compaction.after_commit` hooks and the checkpoint
   `plugin_state_delta` are gone (session schema36, checkpoint schema6; docs/design/plugins2.md).
   Extensions wrap `prepare/assemble` (the draft before assembly) or `complete` (after the commit,
   under the lock); see docs/design/plugin-seams.md. A failure in `complete` propagates with a
   "do not replay" note and no `failed` event, since the compaction is committed.

# Persisted LLM evidence journal

Source anchors (read-only reference, never imported): `src/llm/debug_log.py` (`_append`,
`_emit`, `read_entries`, `read_entries_page`), `src/store/locks.py append_lock`,
`src/store/sessions.py delete_session/fork_session`.

## Ownership

- `sink.JournalFactory(recorded_at=...)` is the `runtime.application.EvidenceFactory`.
  `bind(store=, locks=)` returns a `JournalSink` over THAT runtime's FileStore and
  LockRegistry, with no I/O and no new resource. `server.open_app` wires it.
- `JournalSink.append(session_id, SanitizedRecord)` implements `evidence.contracts.Sink`.
  It receives only records already produced by `evidence.prepare` (sanitized against the
  call's known secrets and secret-named wire keys). This layer never sees credentials and
  never re-sanitizes.
- `append/` encodes BEFORE waiting for the lock (a serialization failure has no file
  effect), then appends under `journal_lock` = `locks.named("evidence", session_id)`.
- `read/tail/` (debug_log) and `read/page/` (analysis_debug, replay source) read under
  the same lock, so they never observe an in-process append half-written.
- `decode/` re-admits a persisted `request` object into typed `RecordedRequest` for
  replay, using the message/schema/schema-envelope codecs of their owners.

Lock order is the runtime rule: session lock first (if the caller holds one), then the
journal lock. Appenders called by logical calls hold their operation's session lock and
take only the journal lock, so replay (which holds the session lock across its draws)
cannot deadlock with its own evidence.

## Lifecycle semantics

- Append-only: no API rewrites, truncates or reorders lines. Undo, compaction and
  restore do not touch it (evidence survives undo, as in source).
- Fork does not copy it (source fork copied only state and checkpoints).
- Session delete removes `sessions/{id}/` (state, checkpoints and this journal) under
  the session lock AND the journal lock, so it waits for active operations and for any
  append/read in progress.
- Durability matches source: one `O_APPEND` descriptor write loop per line, no fsync.
  A crash can lose or tear only the final line. New files are 0600, new parent
  directories 0700, paths confined and symlink-rejecting like FileStore.

## Line format (evidence_version 2)

File `sessions/{session_id}/debug.jsonl`: UTF-8, one compact JSON object per line, each
terminated by exactly one `\n` (JSON escapes keep other newlines out). Keys:

| key | value |
| --- | --- |
| `evidence_version` | `2` |
| `kind` | `"llm_attempt"` (one line per evidence phase of one attempt) or `"event"` (see below) |
| `ts` | ISO-8601 UTC append time from the composition clock |
| `session_id`, `turn_number`, `agent` | observation routing envelope (always present) |
| `attempt`, `guard_retry`, `operation_id` | monotone dispatch attempt, guard retry label, operation id or null |
| `phase` | `pre_credentials`, `credentials_rejected`, `credentials_failed`, `pre_dispatch`, `post_dispatch`, `cancelled` |
| `scope` | `prepare`, `credentials`, `exchange`, `evidence`, `backoff`, `complete` |
| `classification` | `"owner_private"` |
| `submitted_messages` | message documents before adaptation, or null |
| `request` | `{provider, model, api_base, thinking_enabled, destination, destination_kind, messages, body, output_tokens, envelope, response}`; `messages` are the EFFECTIVE adapted messages (the debug drawer reads `request.messages`); `response` is `{kind:"text"}`, `{kind:"json_object"}`, `{kind:"json_schema", name, definition}` or `{kind:"json_schema_envelope", document}` |
| `input_estimate` | `{characters, tokens, basis}` |
| `response` | null before dispatch, else `{dispatched, status, body, body_omission, content, admitted, elapsed_seconds, closed, close_failed, failure_kind, received_bytes, failure_code, usage, cache_hit_tokens, cache_miss_tokens}` |

One physically dispatched attempt has exactly one `post_dispatch` line; replay selects
those. Readers: tail skips undecodable lines (source `read_entries`); page raises
`JournalCorruptError` on any complete invalid line and ignores only an unterminated final
line (torn append). Limits are 1..1000 lines (source `MAX_READ_LIMIT`).

The format is independent of `SESSION_SCHEMA_VERSION`; see
`docs/design/session-schema.md` "Evidence journal format 2". A change to these keys or
their meaning requires bumping `JOURNAL_FORMAT_VERSION` and updating every reader.

## Event lines (kind "event", added in format 2)

`event/` encodes the source's NON-LLM emitters (`src/llm/debug_log.py` `log_*` except
`log_llm_call`) under the source `_emit` envelope: `evidence_version`, `kind: "event"`,
`ts`, `session_id`, `turn_number`, `agent`, `classification: "owner_private"`, then the
source fields at top level. `agent` is the source label because the debug drawer and
analysis tools dispatch on it (`turn_input`, `turn_input_effective`, `undo`, ...).

| agent | producer record | fields |
| --- | --- | --- |
| `turn_input` | turn.input `SubmittedObservation` | `input{speech,thought,action,force_speaker,event,skip}` |
| `turn_input_effective` | turn.input `EffectiveObservation` | `input{speech,thought,action,event,force_speaker,skip}`, `effective_force_speaker`, `transformed_fields` |
| `command_input` / `command_result` | journal `CommandInput` / `CommandResult` | source command fields (`input` is plugin log metadata) |
| `whisper_output_guard` | journal `WhisperOutputGuard` | `character_id, outcome, leaked_tokens, attempt_number` |
| `audible_speech_drop` | journal `AudibleSpeechDrop` | `subject_id, reason, detail` |
| `zone_link_dropped` | turn.canon `ZoneLinkDroppedEvent` | `zone, dropped` |
| `sibling_zones_linked` | turn.canon `SiblingZonesLinkedEvent` | `zone, other, prefix` (turn 0) |
| `witness_clamp` | journal `WitnessClamp` | `subject_id, proposed, kept, lost_share` (derived) |
| `undo` | undo `UndoRecord` | `removed_records` |
| `compact` | compaction.complete `CompactRecord` | `status:"compacted", trigger, checkpoint_id, cutoff_turn_number, evicted_records, kept_records, estimated_context_tokens, threshold_tokens` |
| `drive_scheduler` | journal `DriveScheduler` | `fired, probability, quiet_turns, roll, event_seed` |
| `scenario_contract` | start `ContractWarningRecord` | `status:"operator_ontology", phrases` (turn 0) |
| `time_skip` | turn.canon `TimeSkipEvent` | `ticks, summary, narrative_tick_after` |
| `director_stage` | journal `DirectorStage` | `stage, duration_ms, front_id, attempt, status, proposals` |
| `autonomous_burst` | journal `AutonomousBurst` | `beat_count, first_turn, stop_reason` |
| `unanswered_player` | journal `UnansweredPlayer` | `present_characters` |
| `roteiro_replan` | journal `RoteiroReplan` | `action, reason, front_ids, front_revision, evidence_event_ids` |
| `compaction_status` | compaction.automatic.gate `StatusRecord` | `status, trigger:"automatic", estimated_context_tokens, threshold_tokens, reason, error:null, error_type, error_repr` (never the message) |
| `restore_compaction` | compaction.restore `RestoreRecord` | `restored, reason` |
| `presence_change` / `presence_undo` | presence `PresenceChangeRecord` / `PresenceUndoRecord` | source fields |
| `session_setup_change` | setup `SetupChangeRecord` | `revision, fields` |

`event.observer.JournalEvents` is the real binding of every synchronous event port
(`record(entry)` ports and `InputObserver`); `server.open_app` builds one per runtime and
passes it to every logical case (no no-op defaults remain in the HTTP composition).
Event appends are synchronous because the producer ports are: they rely on the
producer holding the session lock and on no journal critical section awaiting except
delete (which also holds the session lock); a held journal lock raises
`JournalBusyError` rather than tearing a line.

## Still missing producers (reported to their owners)

- `turn.execute` still binds its own no-op `InputObserver` and `CompactLog` and passes no
  `CanonLog`; `TurnSinks` must expose them to receive `JournalEvents`.
- The call-style sinks (`WhisperGuardSink`, `SpeechDropSink`, `RoteiroDecisionSink`) carry
  no session/turn routing, so the HTTP composition cannot bind them; their producers
  should emit the journal records `WhisperOutputGuard`, `AudibleSpeechDrop`,
  `RoteiroReplan` (or equivalent records with routing).
- No destination port yet for `witness_clamp`, `drive_scheduler`, `director_stage`,
  `autonomous_burst`, `unanswered_player`, `command_*`; their line kinds exist.
- Source line shape (`request.payload`, `request.provider_options`, top-level `provider`,
  `model`) is not reproduced; tools ported from the original must read this format.

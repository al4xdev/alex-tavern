# Private session-state backbone: architectural slice, not a running session engine

`read/run.py` owns the canonical snapshot read under the shared session lock. It calls `load/run.py`, which composes actual `FileStore` reading and `decode/run.py` WITHOUT acquiring that lock again. Missing files/JSON null return completed absence. Malformed JSON and decoder failures propagate without repair, fallback, writes or model calls. The private Output and DocumentRead contracts now belong to load; no compatibility re-exports remain in read.

This corresponds to the private `Runner.get_state` boundary (`src/runner.py:3148–3151`), NOT `get_presented_state`, HTTP reader state, setup, a prompt or presentation retry. Its output contains private state and must never be directly returned by a normal reader endpoint. `sessions/reader/read` now composes load→projection→presentation under a separate outer lock owner; its projection is still explicitly unimplemented and rehearsed with finite fixtures.

## Actual status

- Canonical state declarations now distinguish complete characters/scene, subjective ledgers, dispositions, Director direction, fronts/decisions/events/physical receipts, history and undo snapshots from incomplete catalog authoring values.
- The schema35 codec is real: `wire/` holds one module per record family (`characters`, `scene`, `perspective`, `direction`, `physical`, `fronts`, `history`, `state`), all reading through the strict `storage/wire.py` (exact keys, exact JSON types, closed vocabularies, no coercion, errors without values). `decode`, `encode` and `history_encode` call it; `compaction/checkpoint/wire.py` reuses the history codec. Round trips are pinned against the finite schema35 documents.
- `decode` then runs `admit/` (Source `validate_game_fronts` plus the load-path registry checks): `world/physical/admit` for the current world and every input snapshot (identities, scene binding, provenance, unique keys, uniform actor coverage), scene physical authority, direction legality, front presence/physical evidence/graph, presence-edit front snapshots, and automatic checkpoint binding ownership. Messages name the rule, never authored ids/keys (the Source embedded them). The S21 observer is the pending Source oracle for messages and order (`tests/test_session_admission.py`).
- `tests/test_session_state_connections.py` rehearses actual read and decode runs; some tests still install a finite decoder substitute to control lock timing. Real temporary files and `LockRegistry` remain active. Incompatible versions fail before decoding.
- `encode/run.py` writes the FileStore text (indent 2, trailing newline). `sessions/publish` (used by the turn and manual compaction) writes checkpoint then state with the real codecs; `tests/test_compaction_manual_real_codec.py` publishes and reads back with no substitute. The whole-turn parent is still missing. Schema35/checkpoint5 is deliberately selected in docs/design/session-schema.md; no migration is provided.

## Source-shape correspondence

Source references are from the preserved original, not imports. `models.py:82–171,196–342,380–430` supplies the state fields; `narrative_fronts.py:16–103` supplies fronts and receipts; `runner.py:474–544` supplies the whole-input undo anchor. `store/sessions.py:30–35,83–90` supplies the path/absence boundary.

Schema33 introduced grouped history;34 fixes historical authorship. Remaining source wire correspondences are retained:

| Source fields | In-memory boundary |
| --- | --- |
| player.controlled_character_id | control.controlled_character_id; program-only |
| roteiro and its acts | direction and typed Act records; Director-only |
| watcher_quiet_turns, watcher_last_intervention_tick, watcher_silence_spent | watcher record |
| plugin_state | PluginDocuments.by_plugin; opaque external plugin namespaces only |
| scene/body/mood/plugin/perspective/disposition/narrative_tick/roteiro/durable_state/front_state/presence_edit_stack/drive-counter snapshots | InputRecord.before: one UndoSnapshot, now also capturing watcher |
| flat records sharing turn_number/snapshots/checkpoint | InputHistory(compacted_through, inputs), each InputRecord owning zero or more text-only HistoryRecords |
| history Player speaker resolved via current control | historical ActorId captured at production; no Player history marker/fallback |
| remaining SessionState fields | named fields retained explicitly; created_at stays lexical text |

The codec maps these groups and all nested fields explicitly, never filling omissions from dataclass defaults. history_encode produces the canonical timeline wire for checkpoint checksums from the same history codec the state encoder uses, not a second serializer.

## Constraints and unresolved semantics

- `ActorId` and `SessionId` distinguish routing identities, not display labels. Neither proves validity or privacy. History allows ActorId/Narrator, NOT Player; scene/presence retain their separate program-only Player sentinel. No model input or selected presentation payload may receive raw canonical state. Trusted in-process hook context is separate from that payload and is not a sandbox or a model input.
- Core records are not JSON bags. Arbitrary JSON remains only at filesystem ingestion and the explicitly opaque external plugin namespace boundary. A plugin must decode its own document to concrete records before domain work; the wrapper is not authorization.
- Dataclasses and closed vocabularies do not prove admission; `admit/` covers the Source load path. Audience admission and turn-time front admission belong to their operations. No source-malformed-input equivalence is claimed beyond the S20/S21 observations.
- `decode.confirm_identity` rejects a document whose session identity disagrees with its requested path. This is an explicit confinement invariant: the original `load_game` did not make that comparison. Do not describe the rejection as literal source-error parity or rename the document silently.
- `FileStore.read_json` raises on a missing file; the read composition maps precisely `FileNotFoundError` to source absence. It does not catch corrupt JSON, unsafe paths or arbitrary I/O errors as absence. Existing storage confinement/strict-JSON differences remain documented constraints.
- An in-memory snapshot is not a transaction, a canonical cache, a commit receipt or an undo implementation. Future operations must own isolated drafts and update the whole-input revision exactly once; this read must not be nested beneath a parent that already holds its session lock.

The next architectural work is to connect these records to the remaining operation/resource/projection/turn boundaries. This slice is not permission to abandon the global reorganization and distribute unfinished codecs or roles whose consumers are still unspecified.

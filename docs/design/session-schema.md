# Session schema decisions and history

## 36 / checkpoint 6: plugin state leaves the core (Plugins 2, CURRENT)

`SESSION_SCHEMA_VERSION=36`; `CHECKPOINT_SCHEMA_VERSION=6`. Reject 35/5 and every other
version, no migration, default or compatibility reader: a 35 document is refused by its
version before any field is decoded. Decided by the Plugins 2 redesign
(`docs/design/plugins2.md` section 4): the core carries nothing that exists only for
plugins, and plugin-owned persistence lives under the plugin's own storage namespace.

Removed persisted members (every producer and consumer removed together):

- session document: top-level `plugin_state` (the plugin-id to JSON-document map). A
  schema36 document carrying it is refused as an unknown field, not ignored.
- history `inputs[].before` (UndoSnapshot): `plugins`. `before` is now exactly `scene`,
  `turns_since_injected_event`, `bodies`, `moods`, `perspectives`, `dispositions`,
  `narrative_tick`, `direction`, `durable_state`, `front_state`, `presence_edits`,
  `watcher`. Undo therefore restores no plugin documents.
- checkpoint: `plugin_state_delta`. Restoring the newest compaction has no plugin-state
  inversion and no conflict resolvers; the restore response keeps its
  `plugin_conflicts: []` member constant (wire unchanged) and the former plugin-conflict
  409 no longer exists.

Because `before` is part of the hashed history payload, checkpoint `before_history_hash`
and `after_history_hash` of the same logical history differ from their schema35 values
(the synthetic fixture pin in `tests/test_input_history_connections.py` was re-captured).
Hash rules are unchanged. All other semantics of 35/5 below remain current.

## 35 / checkpoint 5: viewer identity projection (round30, superseded)

At round30, `SESSION_SCHEMA_VERSION=35`; `CHECKPOINT_SCHEMA_VERSION=5`. Reject34/4 and all older
or future versions, no migration/default/compatibility. Wire keys remain unchanged;
the bump is for visibility interpretation of retained identity/text data, including
checkpoint snapshots, not a new field. Grouping and historical authorship below remain.

Identity projection now has explicit prose/label modes, containing only
canonical names and PersonViews, never minds/bodies/memory/control. Reader completes
missing other-actor identities anonymously, excludes other actors' thoughts BEFORE
lexical projection, and uses stable historical authors for whisper access. Reader
state is still NOT a model context. Events/receipt admission, full codecs and public
operations remain incomplete, so this is not a complete privacy/parity claim.

The initially rehearsed source-like belief mode was removed before accepting this
family: it had no new consumer and could retain a canonical name despite a believed
alias. No compatibility branch or implicit mapping remains. Prose requires a
PersonView for every other declared actor, failing before preparation if incomplete;
Reader.scope supplies explicit anonymous uncertainty, not a persisted migration.
Label accepts already-authorized viewer labels, not unprojected canonical prose.
Future role contexts must establish their own provenance/visibility, not inherit the
old helper's mixed semantics merely because its original callers used them.

Explicit source conflicts/corrections (agents/perspective419–436): replacement
values are literal strings, not regex backreferences. Canonical names use escaped
literal matching bounded by `(?<!\w)` and `(?!\w)`, case-insensitively: source `\b`
fails to redact `Dr.` and `(Fox)` while incorrectly matching the prefix of `Dr.x`.
Three coordinator regressions reproduced these errors in the initial source-derived
destination helper; no original runtime was executed. Actor-ID matching remains
case-sensitive whole-word matching against declared cast identities, not any C-number.
After sequential source-order passes, remaining declared actor-ID tokens fail closed
rather than leaking through malformed references. No retry or silent fallback.

These are bounded lexical guarantees, NOT semantic recognition of every mention or
proof of knowledge admission. Alias collision effects of sequential passes remain
explicit; labels use their distinct mode to avoid canonical-name reinterpretation.
Visibility selection must precede text projection and presentation transforms.

## 34 / checkpoint 4: stable historical authorship (round29, superseded)

At round29, `SESSION_SCHEMA_VERSION=34`; `CHECKPOINT_SCHEMA_VERSION=4`. Reject all other versions,
including33/3; no migration, default or current-controller fallback. This changes
persisted semantics despite retaining the same wire keys. The grouped wire shape
below remains current, but each text's speaker is a stable historical ActorId or
Narrator, never Player. Input text records capture the submitting actor ID before
later setup/control edits. Actor IDs remain private program identities: names and
viewer-relative references must replace them before model inputs or reader prose.
The scene/presence Player sentinel is a separate program-only contract, unchanged.

Source runner1718–1739 stores Player; setup3866 changes control without rewriting
history; reader_state122–129 resolves that marker using CURRENT control, then uses
the derived author for thought access and audience bypass. This can reattribute
C1's old thought/whisper to new controller C2. Stable authorship is an explicit
invariant correction, not literal equivalence with that source behavior. Do not
remove setup/control switching to preserve the old ambiguity.

InputHistory.validate rejects Player even when wrapped in ActorId at runtime.
The input producer requires a registered, non-reserved actor. History admission
does NOT require all past actors still be in the current cast; projection discards
unknown authors rather than assigning them to the current viewer. Undo does not
reset later control edits; retained records, checkpoint copies/hashes and future
forks preserve the stored author. No current-control alias is permitted in future
Director/Character/Historian, confidentiality, disposition, receipt or label consumers.

Checkpoints now require4 because before_history has these semantics, including
its exact canonical wire hash. Version guards and timeline/author checks execute
before still-incomplete codec policies. Actual public projection, codecs and setup
transactions remain separate missing owners; this decision is not a privacy-ready
whole application or proof of real-model behavior.

## 33 / checkpoint 3: whole-input identity (round27)

Decision under task136r2/autonomous reconstruction: source can accept an input with a resolution but no history text (runner1424–1451/2282–2289/2329–2332), yet allocates/stamps/undoes by text history. That violates whole-input undo and can reuse an input number against later physical provenance. Represent every accepted input exactly once, whether it has zero or many text records. No synthetic narration, hidden compatibility parser, migration or real-data access.

At round27, `SESSION_SCHEMA_VERSION=33`; `CHECKPOINT_SCHEMA_VERSION=3`. Now superseded by34/4 above, not accepted as a fallback. Production codecs remain explicit incomplete policies. These version checks precede those policies. This was a new persisted representation, not literal wire parity with the original.

### Current wire shape

Root session keys and all non-history wire conventions remain as already declared by the schema32 reference fixtures. The history value is now an object:

- `compacted_through`: nonnegative integer, the prefix no longer represented by active undo anchors.
- `inputs`: ordered array of input objects with `turn_number`, `before`, `automatic_compaction_checkpoint_id`, `records`.
- Numbers are contiguous from compacted_through+1. Current input number is the last input number, or compacted_through when the suffix is empty; next input is current+1. No separate current-turn counter is persisted.
- `records` is an array of text objects with `speaker`, `content`, `content_type`, `input_transformed`, `audience`, `audience_origin`. No repeated turn, snapshot or checkpoint fields per text. An accepted recordless resolution has an actual input object with `records=[]`, not a fake public/history row.
- `before` has exactly UndoSnapshot's concrete field names: `scene`, `turns_since_injected_event`, `bodies`, `moods`, `perspectives`, `dispositions`, `narrative_tick`, `direction`, `durable_state`, `front_state`, `presence_edits`, `watcher` (schema36 removed `plugins`, the former plugin-id→JSON-document map). Nested values retain the already-defined source wire conventions. watcher is `{quiet_turns,last_intervention_tick,silence_spent}`.

Checkpoint3 retains the checkpoint2 field names but before_history is the SAME history object above. before/after history hashes cover the canonical JSON of that WHOLE object, including compacted_through and input anchors. Hash persisted wire, never asdict of core records. Source canonical hashing uses sorted keys, compact separators and Unicode UTF-8. before_story_summary hashes remain independent. Checkpoint metadata/stack reference semantics remain distinct from payload hash admission.

### Ownership and behavior changes

An input owns one anchor and automatic-checkpoint reference. The caller still proves acceptance and admission before publication: creating an InputRecord is not proof that a narrative resolution was accepted. No-op/discarded drafts must not create a canonical input record or advance the step. Revision remains a separate canonical mutation counter.

Compaction evicts whole input groups, advancing compacted_through to cutoff-1 and retaining the suffix. The retained window counts inputs, including recordless ones. A manual compaction followed by undo of every retained input must keep that boundary: a new input cannot restart at1 while world provenance remains at a later step. An automatic undo restores checkpoint.before_history INCLUDING its previous compacted_through, summary and stack, then restores the input anchor. Manual restoration must validate hashes, restore the prefix boundary and append later input groups, including empty ones. Immutable checkpoint conflicts remain errors, not invented resurrection/migration.

WatcherState is now also captured in UndoSnapshot. Source runner3951–4000 mutates it during input processing but runner3225–3249 does not restore it. Restoring this input-owned state is an explicit whole-input-undo correction, not claimed source equality. Later body.name identity edits remain preserved while outfit/physical_description/moods restore as in source; controls/config/identity metadata are not blanket-reset.

Reader projection flattens only text records and inherits turn_number from the containing input. No anchor or empty-input marker enters prose/model context. canUndo is the availability of an input anchor, not visible text; the current turn of a presentation uses the timeline even if no text is visible. HTTP reader row shape remains unchanged. This deliberately repairs source recordless/invisible-input undo availability, not privacy policy relaxation.

All existing destination consumers/fixtures must change together; missing parents/roles/SDK/replay/compaction services must consume this contract when composed. Input numbering still reuses the undone branch's number as source does; it is NOT a unique attempt identifier. Raw-log retry/replay attempt correlation remains an explicit separate missing contract, not solved by this schema.

## Evidence journal format 2 (`sessions/{id}/debug.jsonl`)

A persisted per-session file, but NOT part of the session state document, undo
snapshots, checkpoints or forks, so it does not bump `SESSION_SCHEMA_VERSION`. It has
its own `JOURNAL_FORMAT_VERSION=2` (`backend_logic/llm/evidence/journal/contracts.py`);
every line carries `evidence_version: 2` and `kind: "llm_attempt"` or `kind: "event"`.
History: 1 = llm_attempt lines only; 2 = adds the closed non-LLM event union (source
`log_*` emitters, source `agent` labels). Format-1 lines are not read by replay (no dual
parser); no persisted format-1 data exists outside tests. Full key table,
locks and lifecycle: `backend_logic/llm/evidence/journal/README.md`.

Decision: the line is a direct projection of `SanitizedRecord` (already sanitized by
`evidence.prepare`) plus `ts`, with the routing envelope `session_id`, `turn_number`,
`agent` at top level like the source journal. It is not the source line shape
(`request.payload`, `request.provider_options`, top-level `provider`/`model`); readers
written against the original must be ported, with no dual parser. Append-only, survives
undo/compaction/restore, not copied by fork, removed by session delete under the session
and journal locks. A change to keys or meaning requires a journal version bump and a
coordinated update of all readers (debug_log, analysis_debug, replay, debug drawer).
Non-LLM events are persisted as `kind: "event"` lines (format 2); producers that still lack a bound port are listed in the journal README.

## Presentation retention document 1 (`sessions/{id}/presentation.json`)

A persisted per-session recovery file, NOT part of the session state document, undo
snapshots, checkpoints or forks, so it does not bump `SESSION_SCHEMA_VERSION`. It carries
its own `schema_version: 1` (`backend_logic/sessions/presentation/contracts.py`) and is the
Source's presentation document 1 (runner.py 3041-3124): `{"schema_version": 1,
"operations": {<operation>: {"operation_id", "revision", "viewer_id", "payload"}}}`, one
entry per operation, `turn`, `suggestions` or `opening-suggestions`, replaced by the next
retention of that operation. A `turn` payload is the committed turn already projected for
the controlled character, the turn response without `error`
(`backend_logic/sessions/presentation/turn_wire.py`); it never holds canonical beats or
another viewer's private text.

Decision: retaining the turn adds no version. The entry shape is the one the Source wrote
under version 1, the document root is unchanged, and destination version-1 files written
before the turn was retained are valid version-1 documents. A version bump would instead
make every existing session's retention fail (an unsupported document refuses retention,
as in the Source) without any semantic change. Any other version is refused, never
migrated; an entry is decoded strictly only when its operation is retried, and a document
or entry that does not decode is an error, not a default. Written and read under the
session lock; removed with the session directory by delete.

## Prior reference versions

32 / checkpoint2 were the preserved source shapes used by finite fixtures before round27; no destination production codec was implemented for them. They are not accepted fallback formats after this decision. Original runtime/data remain untouched. See original local round26 identity/effects inventories and round27 receipt for source references, scope, tests and limitations.

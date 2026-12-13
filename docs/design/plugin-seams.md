# Plugin seams: where each former hook is wrapped

The hook SDK (`TurnHooks`, `InputFilter`/`OutputFilter`, `SchemaExtension`, plugin state) is
gone from the core (`docs/design/plugins2.md` section 4). Every place a hook used to run is now
an ordinary vertical package whose `run.py` a Plugins 2 **wrap** replaces
(`wrap(original_run) -> run` with the exact signature, `docs/design/plugins2.md` section 3).
The core runs in those packages are identities or the real domain step; no core code knows a
plugin exists.

Conventions shared by every seam below:

- Pipelines call a seam as `module.run(...)` (`from .x import run as alias` then
  `alias.run(...)`), so the wrapped binding is what runs. Tests install stand-in wrappers the
  same way: `monkeypatch.setattr(alias_module, "run", fake)`.
- Sync seams take sync wrappers only; async seams stay async.
- A seam receives no session/operation context beyond its own arguments. A wrapper that
  needs the session id, turn number, operation id or viewer reads it from the
  `dev.alex-tavern.scope` prerequisite plugin (`docs/design/plugins2.md` section 5), which
  wraps the operation entry runs: `sessions.turn.execute`, `sessions.suggest.actions`,
  `sessions.openings`, `sessions.reader.read`, `sessions.reader.history`, `sessions.setup`
  (`update_session_setup`), `sessions.undo`, `sessions.compaction.manual`,
  `sessions.compaction.restore`, `sessions.start` and `sessions.presentation.retry` are the
  core entry runs available to it.
- "Canonical" means internal ids and every private text; such a value must never reach a
  model prompt or reader prose through a wrapper. "Projected" means the controlled
  character's viewer projection (visibility selected, then identity text projection),
  exactly what the reader would receive.
- Pre-commit seams sit before the admission of their operation: what a wrapper returns is
  admitted like core output, so an invalid change fails the operation with nothing written.
- Post-commit (`committed`) seams receive a detached copy of the published state: changes
  are never saved and never reach later core steps. An exception propagates with a note
  ("... already committed; do not replay/repeat it"); callers must not retry the operation.

All package paths below are under `backend_logic.`.

## Summary

| former hook | run target | signature | sync | projected |
|---|---|---|---|---|
| session.start | `sessions.start.request` | `(initial: Input, *, store, locks, assets, presets) -> Setup` | async | no (request data) |
| session.before_commit | `sessions.start.candidate` | `(initial: SessionState) -> SessionState` | async | no |
| session.after_commit | `sessions.start.committed` | `(initial: SessionState) -> None` | async | no |
| narrator.context | `roles.director.beat.context` | `(initial: Input) -> tuple[str, ...]` | sync | no (Director) |
| narrator.schema | `roles.director.beat.schema` | `(initial: Input) -> dict[str, JsonValue]` | sync | public names |
| narrator.call / narrator.output | `roles.director.beat` | `(initial: Input, *, call: ModelCall) -> DirectorBeatProposal` | async | no (Director) |
| (decoder, extra fields) | `roles.director.beat.decode` | `(initial: Input) -> DirectorBeatProposal` | sync | no (Director) |
| narrator.result | `sessions.turn.moods` | `(initial: Input) -> SessionState` | async | no |
| character.call / character.output | `roles.character.act` | `(initial: Input, *, call: ModelCall, on_whisper_guard: WhisperGuardSink \| None = None) -> CharacterOutput` | async | the speaker's own mind |
| engine.input | `sessions.turn.input.transform` | `(initial: InputTexts) -> InputTexts` | async | submitted texts |
| engine.output "turn" | `sessions.turn.present.output` | `(initial: TurnResult) -> TurnResult` | async | yes |
| engine.output "history" | `sessions.reader.history.present` | `(initial: list[ReaderHistory]) -> list[ReaderHistory]` | async | yes |
| engine.output "state" | `sessions.reader.present` | `(initial: ReaderState) -> ReaderState` | async | yes |
| engine.output "suggestions" | `sessions.presentation.present.suggestions` | `(initial: SuggestionsPayload) -> SuggestionsPayload` | async | the controlled character's own suggestions |
| engine.output "opening-suggestions" | `sessions.presentation.present.opening_suggestions` | `(initial: OpeningSuggestionsPayload) -> OpeningSuggestionsPayload` | async | scenario-only text |
| suggestions.output | `roles.suggest.moves` | `(initial: Input, *, call: ModelCall) -> list[SuggestedMove]` | async | the controlled character's own context |
| turn.before_commit | `sessions.turn.candidate` | `(initial: SessionState) -> SessionState` | async | no |
| turn.after_commit | `sessions.turn.committed` | `(initial: SessionState) -> None` | async | no |
| undo.before_commit | `sessions.undo.candidate` | `(initial: SessionState) -> SessionState` | async | no |
| undo.after_commit | `sessions.undo.committed` | `(initial: SessionState) -> None` | async | no |
| compaction.before_commit | `sessions.compaction.prepare.assemble` | `(initial: Input, *, encode: HistoryEncoder) -> Assembled` | sync | no |
| compaction.after_commit | `sessions.compaction.complete` | `(initial: Input, *, log: CompactLog, emitter: Emitter) -> Compacted` | async | no |
| restore (after commit) | `sessions.compaction.restore.committed` | `(initial: SessionState, *, result: Restored) -> None` | async | no |
| provider registration | `runtime.providers.builtin` | `() -> tuple[Provider, ...]` | sync | n/a |

Lower level and shared, not a hook replacement: `sessions.publish`
(`(initial: Input, *, store, announce=...) -> Output`, sync) is the single durable write of
every operation. A wrapper there runs after admission, so it must not change the candidate;
prefer the per-operation `candidate`/`committed` seams.

## Session start

Order inside `sessions.start.run`: `request` -> draft -> `candidate` -> physical and state
admission -> publish -> `committed` -> contract warnings. Start takes no session lock: the new
session id is unpublished until the single write.

- `sessions.start.request`: the former `session.start`. Sees the caller's `Input` (characters,
  scene, scenario name, presets, directives) and returns the resolved `Setup` the draft is
  built from. A wrapper usually calls the core then edits the `Setup`. A `Setup` with no
  characters is refused by the core ("The session needs at least one character.").
- `sessions.start.candidate`: the former `session.before_commit`. Sees the complete canonical
  draft at revision 0 before any admission or write; may return a changed state, which is
  admitted like the core draft.
- `sessions.start.committed`: the former `session.after_commit`. Sees a detached copy of the
  published state. Failure note: "Session already committed; do not start it again".

## Director beat (`roles.director.beat`, called by `sessions.turn.beat`)

Order inside `roles.director.beat.run`: prompt preparation (calls `context`) -> `schema` ->
model call -> structured admission against that schema -> `decode`. `sessions.turn.beat`
then re-admits whatever `roles.director.beat.run` returned against the session
(`validate_canonical_proposal`), so a wrapped proposal still cannot name an absent actor or a
missing event occurrence.

- `context` (former `narrator.context`): sees the admitted `characters`/`scene` (canonical,
  keyed by internal ids; the Director may see private sheets), the public `references` and
  the pending-decision lines. Returns the lines rendered verbatim, in order, under
  `PLUGIN CONTEXT:` in the Director user prompt; an empty tuple omits the section. Lines must
  name actors by `references.public` names, never ids, and must not single out the controlled
  character (the input deliberately does not expose control). The Source put plugin lines
  before the decision lines: prepend to reproduce that.
- `schema` (former `narrator.schema`): sees the public names, the forced public speaker, the
  physical context and whether pressure was requested. Returns the closed JSON schema the
  request carries (`additionalProperties: false`); structured admission enforces it.
- `roles.director.beat` itself (former `narrator.call` and `narrator.output`): a wrapper may
  replace the call (not calling `original_run`, `call` unused) or post-process the decoded
  `DirectorBeatProposal`. Its result is re-admitted by `sessions.turn.beat`.
- `decode`: strict for the core fields. It refuses any key the core schema does not declare
  ("Director response carries fields the core schema does not declare"). There is no
  `DirectorBeatProposal.extensions`.

### Carrying an extra Director field

1. Wrap `roles.director.beat.schema`: call the core, add the property to `properties` and,
   when mandatory, to `required`.
2. Wrap `roles.director.beat.decode`: copy `initial.document`, pop the extra key, keep its
   value for your own plugin (for example in a typed per-operation slot of
   `dev.alex-tavern.scope`), then call the core with
   `dataclasses.replace(initial, document=rest)`.
3. Consume the kept value from another wrapper of the same operation (for example
   `sessions.turn.moods`, which receives the proposal and the draft).

A schema wrapper alone makes every turn fail in the strict decoder; that is intended. The
recipe is exercised by
`tests/test_director_beat.py::test_schema_and_decoder_wrappers_carry_an_extra_field_the_core_never_sees`.

## Turn resolution

- `sessions.turn.moods` (former `narrator.result`): runs once per accepted beat, after its
  narration and character replies, under the session lock, on the turn's isolated draft.
  `Input(state, proposal)`; the core applies `proposal.mood_updates` and returns the draft.
  The returned draft must keep the beat's admitted `durable_state` and `front_state`
  unchanged, otherwise the turn fails ("Mood resolution mutated admitted physical/front
  state") with nothing written.
- `roles.character.act` (former `character.call` and `character.output`): one call per
  speaker. `Input(prompt, session_id, turn_number, whisper_exposed)`: the speaker's own mind,
  viewer-scoped memory and perceptions, never another character's private sheet and never a
  control marker. Returns `CharacterOutput(speech, thought, action_intent)`. The core role's
  guards (physical action, whisper leak, repetition) run inside the core run; a wrapper that
  post-processes after `original_run` is not re-guarded and must keep speech/thought free of
  physical enactment. `sessions.turn.speakers` then computes the audiences of the records
  from the scene itself, so a wrapper cannot widen a whisper or zone audience.

## Input (`sessions.turn.input.transform`, former `engine.input`)

Called by `sessions.turn.input.resolve` under the session lock, after the raw submission is
observed and routing (force speaker, skip, audience) is decided from the submitted texts, and
before the effective observation and the history records. Sees and returns `InputTexts`
(`speech`, `thought`, `action`, `event`). A wrapper may reword a field but never populate or
erase one (emptiness is compared after `strip()`). Any exception, or that violation, becomes
`BoundaryError("input", "turn", operation_id=None, committed=False)` before commit: nothing is
written. Changed fields are recorded as `transformed_fields` and as `input_transformed` on the
records.

## Presentation (former `engine.output`)

Every presentation seam runs after the per-viewer projection, on what the reader would
receive, and only changes text the core already selected for that viewer. The canonical value
is never passed to it.

- "turn": `sessions.turn.present.output`. `sessions.turn.execute` (under the turn lock, after
  the commit and after `sessions.turn.committed`) projects the turn in `sessions.turn.present`
  and hands the projection to `sessions.presentation.present`, which retains it in
  `presentation.json` under a new operation id BEFORE calling the seam. Sees the whole
  projected `TurnResult` (every beat, character responses with other actors' thoughts already
  removed, `effective_input`, `transformed_fields`, compaction summary); the canonical beats
  are never retained or passed. Failure: `BoundaryError("output", "turn",
  operation_id=<retained id>, committed=True)` (`operation_id=None` when the retention itself
  failed). `sessions.presentation.retry` calls the seam again on the retained projection, like
  the suggestions below, still reporting `committed=True` if it fails; it does not re-project
  (the retained value is the projection at the same revision and viewer, both verified).
- "history": `sessions.reader.history.present`, called by `sessions.reader.history` under the
  session lock. Sees the projected rows already limited by the request. Failure:
  `BoundaryError("output", "history", None, committed=False)`; nothing is retained.
- "state": `sessions.reader.present`, called by `sessions.reader.read` (GET state),
  `sessions.setup` (presence/control edits) and `sessions.undo` (after its commit). Sees the
  projected `ReaderState`. Failure: `BoundaryError("output", "state", None, committed=False)`
  in all three callers (setup and undo have already published; see notes).
- "suggestions": `sessions.presentation.present.suggestions`; "opening-suggestions":
  `sessions.presentation.present.opening_suggestions`. Called by `sessions.presentation.present`
  under the session lock. The canonical payload is retained in `presentation.json` BEFORE the
  seam runs; a failure becomes `BoundaryError("output", <operation>, operation_id=<retained
  id>, committed=False)`. `sessions.presentation.retry` (HTTP
  `GET /session/{id}/presentation/{operation}?operation_id=...`) re-runs the same seam on the
  retained payload, under the lock, with no model call; it refuses a superseded operation
  (different operation id, revision or controlled character).

## Suggestions (`roles.suggest.moves`, former `suggestions.output`)

Called by `sessions.suggest.actions` under the session lock. `Input` is the controlled
character's own context (target id, viewer perspective, history, scene, directives), blind to
control ownership. Returns the three `SuggestedMove`s. The result is retained before the
presentation seam, so a wrapper's change here survives a presentation retry.

## Commit seams

- `sessions.turn.candidate` (turn.before_commit): the whole-input canonical draft after every
  beat and the post-turn observers, under the lock, before the front admission and the single
  revision advance. May change mind, scene or history text, but not `durable_state`,
  `front_state` or `compaction_stack` ("Observer or pre-commit stage mutated admitted
  protected state", nothing written).
- `sessions.turn.committed` (turn.after_commit): after publication and, when prepared, the
  automatic compaction completion; under the lock, before presentation. Failure note: "Turn
  already committed; do not replay it".
- `sessions.undo.candidate` (undo.before_commit): the canonical state with the last input
  removed and its snapshot restored, at the base revision, under the lock, before the revision
  advance and the state/presence admission.
- `sessions.undo.committed` (undo.after_commit): under the lock, before the undo log entry and
  the presentation. Failure note: "Undo already committed; do not repeat it".
- `sessions.compaction.prepare.assemble` (compaction.before_commit): pure and sync, under the
  lock, for manual and automatic compaction. `Input(binding, before, partition, draft,
  pressure, context_max)` where `draft` is `Draft(history, story_summary)`. Change the draft
  in `initial` before calling the core, which checks it and computes the hashes; changing
  the returned `Assembled` would bypass both.
- `sessions.compaction.complete` (compaction.after_commit): after publication, under the lock,
  for both compaction flows. A wrapper that awaits before `original_run` sees the state before
  the compaction log entry and completed event; after it, the state after them. Failure note:
  "Compaction already committed; do not replay it"; it is not reported as a failed compaction.
- `sessions.compaction.restore.committed`: only for a restore that happened (`Restored`), under
  the lock, after the restore log. Failure note: "Compaction restore already committed; do not
  repeat it". A refusal (`NotRestored`) does not call it.

## Providers

`runtime.providers.builtin.run()` returns fresh `(Llama(), DeepSeek())`; the application
registers each through `providers.register`, so a later entry with the same name replaces an
earlier one in place. Wrap it to add or replace a provider; the core keeps no other list.

A provider is one object implementing the config, request, credential and extraction ports
of `runtime.providers.contracts.Provider`; the official provider plugins (`plugins/openrouter_provider`,
`plugins/grok_supergrok`, `plugins/codex_oauth`) use these ports unchanged, with no core edit:

- Secrets: a static key is a declared `secret_fields` entry, owned by core config (redacted on
  `/config`, blank submission keeps the stored value) and reaching `resolve` only through the
  admitted `TargetConfiguration`. OAuth providers declare no secret field (so no API-key
  fallback exists) and keep their grant in the plugin's storage space
  (`backend_logic.plugins.space`), never in config.
- Recovery: `resolve` may return `refreshable=True` credentials. The logical call spends its
  single recovery either on a generation 401 or on `CredentialRejectedError` raised by
  `resolve` (for example a catalog 401 before generation) and then calls `resolve` again with
  `rejected`; the provider rotates exactly that generation, without its own retry loop.
- Streaming: `prepare` returns `envelope="sse"` and `extract` receives the framed events.
- Control plane: an OAuth provider's owner routes join `backend_frontend.http.extensions`
  (mounted at `/plugins/<id>`, behind the Origin + `X-Tavern-Token` guard). The provider and
  the router are produced by separate core runs, so the plugin keeps one process-wide owner of
  its rotating grant (one per credential file, created on first use); the router's FastAPI
  `lifespan` (merged into the application's by `include_router`) closes it at shutdown, which
  stops pending authorization but keeps the persisted grant.

## Notes and known gaps

- The HTTP adapter maps every `BoundaryError` to the Source wire (main.py 194-206): 503
  `{"error": "engine_transform_failed", "detail", "phase", "operation", "operation_id",
  "committed"}`. The frontend retries through `GET /session/{id}/presentation/{operation}`
  only for an output failure carrying an operation id (turn: also `committed: true`).
- Undo and setup presentation failures report `committed=False` although their state is
  already published. This is the Source behavior (`committed=operation == "turn"` in
  `_present_output`), kept as the oracle: the frontend treats them as a failed read and
  reloads the view; nothing is retained for them.
- Router and command seams: `backend_frontend.http.extensions` and
  `backend_logic.commands.registry` (`docs/design/plugins2.md` section 4).

# Differential parity harness (ref vs D)

Runs the same scripted HTTP scenario against the original product (isolated copy
`.dumps/parity/ref`) and this reconstruction, with both backends pointed at a
deterministic local fake LLM, then diffs the exact effective LLM request payloads
and the HTTP results. No provider, no network beyond `127.0.0.1`, no real `.data`.

## Run

```fish
cd /home/alex/git/my/alex-tavern2
.venv/bin/python tools/parity/parity.py --controls          # all scenarios, ~10-15 min
.venv/bin/python tools/parity/parity.py --scenario turma    # one scenario (repeatable)
```

Outputs (all gitignored, under `.dumps/parity/`):

- `report.md`: per-scenario summary, root causes, per-step tables, classified divergences.
- `control_ref_vs_ref.md`, `control_d_vs_d.md`: determinism controls; each must show 0 divergences,
  otherwise the harness (not the product) is the source of noise.
- `runs/<side>/<scenario>/`: `http.jsonl` (every HTTP step), `llm.jsonl` (every LLM request body,
  arrival index, arrival/answer times, active step, chosen fixture rule, answer), backend/fake
  stdout+stderr, and the scenario's own data root.

Single pieces: `drive.py [ref] [d] [--scenario X] [--suffix=2] [--discover]`,
`compare.py [--left ref --right d] [--scenario X]`.

## Scenarios

Each scenario boots a fresh backend with its own data root; optional machinery is enabled only
through that side's real `config.json` (written before boot, identical on both sides).

| scenario | config overrides | exercises |
|---|---|---|
| `core` | none | thorn-lyra: openings, public/thought, whisper, action, suggest, undo, fork, manual compact, restore, setup GET, delete (step ids unprefixed) |
| `catalog` | none | presets CRUD (+ synthetic 256x256 WebP avatar, conflicts, builtin immutability), scenarios CRUD, scenario-defaults (unnamed, every builtin, missing), commands list/execute-missing, start from saved user scenario, session avatars routes, config PUT valid/invalid |
| `turma` | auto events p=1.0, burst 3 | turma-dos-portais-pt with 4 of 21 present and 3 zones (one inaudible), whisper, skip with auto event (`drive_event_seed`) and 2-beat burst via a pending decision, manual event (`roteiro_front_plan` event rewrite), invalid skip, presence remove/add/stale/without-controlled, presence undo x3, setup PUT (+stale), SSE compaction (`Accept: text/event-stream`, event sequence compared) |
| `roteiro` | roteiro + alignment on, burst 3 | roteiro compile/maintain/event rewrite, fronts and front scheduler, `alignment_impulse`, 2-beat burst, undo |
| `longrun` | none | 22 public turns (perspective memory accumulation; ref revises at 20 digest lines, src/agents/perspective.py:443) |
| `autocompact` | automatic compaction at 1% | automatic compaction before every turn, undo and restore after it |

Auto events: ref rolls `random.Random(f"{session_id}:{turn}")` (src/drive.py:50) with uuid4
session ids, so a probability strictly inside (0, 1) is not reproducible from outside. With
`auto_event_base_probability = auto_event_max_probability = 1.0` the roll (in [0, 1)) always fires,
which is deterministic; `turma` uses that.

Unreachable from configuration on ref (not compared): `watcher_enabled` and
`disposition_feedback_enabled` are read by ref's Runner (src/runner.py:3947,3964,3980) but
`validate_config` (src/config.py:92-215) rebuilds the config from a fixed key list that omits
them, so no ref deployment can turn them on; `front_lifecycle` (src/front_planner.py:756
`request_front_plan`) has no caller.

## Files

- `fake_llm.py`: OpenAI-compatible `POST /v1/chat/completions` on loopback. Chooses the answer by
  `response_format.json_schema.name` and the first `fixtures.json` rule whose `when` substrings
  occur (and `unless` substrings do not) in the messages. The scripted answer is deep-merged over a
  value synthesized from the request's own schema and validated against it with the products'
  keyword subset. Unknown schema, no matching rule or invalid answer -> HTTP 500, logged.
  `--discover` synthesizes answers for unknown schemas; it is only an authoring aid for new
  fixtures and is never used by `parity.py`.
- `drive.py`: scenario scripts (above). Pre-writes the same `config.json` for both sides (ref schema v2; `llama_cpp` with
  `api_base` = fake LLM, `auto_event_enabled=false` because ref seeds the roll with the random
  session id, `compaction_keep_recent_turns=1` so manual compaction has work) and ref's
  `plugins/bootstrap.json` first-boot marker (otherwise ref syncs the plugin hub from GitHub). Proxy
  env vars point at a dead loopback port as a second network guard. Starts ref with
  `uvicorn src.main:app` and D with `python -m backend_frontend.http.server`, takes the access token
  from `GET /bootstrap` (header `x-tavern-token`, kept in memory only, redacted in evidence), then
  drives: bootstrap, config, scenarios, scenario-defaults, start (`thorn-lyra`, controlled `C1`
  Thorn, browser-shaped payload), state, opening suggestions, public speech + thought, whisper to
  `C2`, action, suggest, state/history, undo, fork, compact, restore_compaction, setup, config,
  sessions, delete. If D rejects the browser start payload it retries with a flat adaptation
  (`start_adapted_flat`) so later steps stay comparable.
- `compare.py`: per scenario, normalizes only volatile values (session ids by role, timestamps,
  loopback ports, uuids, wall-clock keys; listed in the report), canonicalizes the LLM call
  sequence only inside windows of calls that overlapped in flight at the fake (the fake answers
  after a fixed 60 ms, so concurrently issued calls overlap and dependent calls cannot), pairs
  same-step/same-schema calls by exact then best content match, and diffs request keys,
  `max_tokens`, `response_format` and every message, then HTTP status, content type and body per
  JSON path (SSE as parsed frames, binaries by sha256/size).
- `classifications.json`: fnmatch rules on divergence ids -> class (a) D bug, (b) documented
  redesign, (c) harness artifact, (d) original bug, with evidence notes; `observations` lists shared
  original quirks. Unmatched divergences appear as UNCLASSIFIED (there are deliberately no
  catch-all rules). The report lists rules that matched nothing; after a product fix remove them,
  since a stale rule can mislabel a new divergence.
- `fixtures.json`: scripted answers for every schema the scenarios reach on either side
  (scenario_opening_suggestions, narrator_turn, character_response, prose_narration,
  perspective_identity, memory_revision, relationship_appraisal, character_move_suggestions,
  summarizer_output, drive_event_seed, alignment_impulse, roteiro_front_plan) plus synthesized
  answers for roteiro_delta_audit, watcher_causal_intervention, front_lifecycle and
  narrator_suggestions in case a side reaches them. Rules match on request content only (never
  arrival order); `$each` (one item per schema enum value) and `{{last:REGEX}}` templates resolve
  from the request itself. Rule order is latest-input-first because history accumulates;
  catch-all `*.fallback` rules sit last and still fail schema validation loudly on a wrong roster.

- `runlock.py`: exclusive `flock` on `runs/.lock`; `parity.py`, `drive.py` and `compare.py` take
  it so concurrent invocations (several agents) serialize instead of rewriting a run mid-compare.
- `drive.py` opens a fresh connection per request (no keep-alive): after an unhandled 500 a
  server may drop the socket, which would otherwise turn the next step into a spurious reset.
- A backend that fails to boot is recorded as a `<scenario>.backend_boot` step (status -1, stderr
  tail) and the remaining scenarios still run.

Typecheck: `cd tools/parity && ../../.venv/bin/mypy --strict --disallow-any-explicit *.py`.

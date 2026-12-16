# Owner tools

Debug and experiment tools that run outside the normal runtime. They are scripts: run them as
`uv run python tools/<name>.py` (each adds the repository root for the application packages
and imports its sibling tool modules directly; there is no `tools` package).

None of them keeps a second implementation of an application contract. Session operations go
through the application's HTTP API; offline reads use the journal page reader
(`backend_logic/llm/evidence/journal`) and the session state read/decode runs through
`tools/tool_evidence.py`. They read only the current evidence journal (format 2) and session
schema; there is no legacy-log support. Debug journals and canonical states are private owner
evidence (prompts, thoughts, whispers): keep exports under `.dumps/`.

`tools/parity/` (differential parity with the original, see its own README) and
`tools/plugins/cli.py` (plugin authoring, see `docs/design/plugin-authoring.md`) are separate.

## Debug MCP server (`mcp_server.py`)

A separate stdio process; it never participates in role model calls and holds no provider
configuration or credentials. `.agents/mcp.json` registers it as `alex-tavern-debug`:

```fish
uv run python tools/mcp_server.py --roleplay-url http://127.0.0.1:8889 --replay-url http://127.0.0.1:8888
```

Read-only tools are prefixed `inspect_`, state-changing ones `mutate_`. Mutations, the canonical
analysis endpoints and replay use the app's `X-Tavern-Token`, obtained from `/bootstrap`.

| Category | Tools |
|---|---|
| Inspection | `inspect_api_routes`, `inspect_sessions`, `inspect_session_state` (presented state), `inspect_session_history`, `inspect_debug_log`, `inspect_replay_status` |
| Session mutation | `mutate_start_session`, `mutate_fork_session`, `mutate_submit_turn`, `mutate_request_suggestions` |
| Confirmed destructive mutation | `mutate_undo_turn`, `mutate_compact_session`, `mutate_restore_compaction` (require `confirm=true`; otherwise a `ToolError` before any HTTP request) |
| Replay cursor | `mutate_reset_replay`, `mutate_seek_replay` |
| Recorded calls | `replay_extract_call` (read only), `replay_llm_call` (spends real provider tokens through the app's replay route) |

`replay_extract_call` selects, like the app's replay case, the `post_dispatch` attempt lines of
the journal's first page (`analysis_debug`); a journal over 1000 lines is refused. Session and
scenario deletion are not exposed. History/debug limits are 1..1000.

## Recorded calls (`replay_call.py`)

```fish
uv run python tools/replay_call.py --app-url http://127.0.0.1:8889 \
  --session-id <id> --agent director --turn-number 1 --extract-only \
  --output .dumps/replays/source.json

# Requires consent and preregistration; spends real provider tokens.
uv run python tools/replay_call.py --app-url http://127.0.0.1:8889 \
  --session-id <audit-id> --agent director --turn-number 1 --execute --transport curl --runs 4 \
  --source-file .dumps/replays/source.json --output .dumps/replays/result.json
```

The extract output is `{record, payload_sha256, schema_sha256}`: the journal line and the semantic
hashes of its `request.body` and `request.response`. `--source-file` maps it to the replay route's
archived source (`session_id, agent, turn_number, request, payload_sha256`); the app verifies the
hash and the provider/model/endpoint before any provider access. Output paths must be fresh and
outside runtime data. Factor ranges beyond `runs` are validated by the app's replay case.
Load the provider's replay skill and preregister before any `--execute`.

## Deterministic tape replay (`replay_llm.py`, `replay_session.py`)

1. Serve a session's accepted outputs (dispatched attempts without a failure, in append order):

   ```fish
   uv run python tools/replay_llm.py .data/sessions/<source-id>/debug.jsonl
   ```

   `POST /v1/chat/completions` returns the next output; strict mode (default) refuses a
   plain-text/structured mismatch. Controls: `GET /health`, `GET /replay/status`,
   `POST /replay/reset`, `POST /replay/seek/{position}`.

2. Run an isolated development instance (its own `ROLEPLAY_DATA_DIR`) whose active provider is
   `llama_cpp` with `api_base` `http://127.0.0.1:8888/v1`. Never point the owner's Grok OAuth
   setup at the tape.

3. Recreate and compare:

   ```fish
   uv run python tools/replay_session.py .data/sessions/<source-id>/debug.jsonl \
     --app-url http://127.0.0.1:8889 --scenario thorn-lyra --output-dir .dumps/replays/run-1
   ```

   Turns come only from the journal's `turn_input` event lines (speech, thought, action,
   force_speaker, event, skip). After each turn the canonical state (`analysis_state`) must end at
   that turn; compaction is triggered when the source has a `summarizer:*` output; accepted
   `{turn_number, agent, response}` sequences are compared in order. `--source-checkpoint`
   (a current compaction checkpoint) compares the before/after history and summary checksums
   with the checkpoint codec's own hashing; `--source-final` compares the final canonical state
   minus `session_id`/`created_at`. The console report names differing parts only.

## Playtests (`playtest_harness.py`, `playtest_http.py`, `playtests/`)

```fish
# Existing app (sole owner of plugins, provider and credentials): new experimental sessions.
uv run python tools/playtest_harness.py tools/playtests/micro_character_role.json \
  --app-url http://127.0.0.1:8889 --provider grok_supergrok --llm-timeout 300 \
  --output-dir .dumps/tasks/grok-playtest

# Standalone: an in-process isolated app over <output>/runtime, llama_cpp at --llm-host.
uv run python tools/playtest_harness.py --model-label gemma --repeat 2 --max-in-flight 1
```

Both compositions drive the same HTTP routes. `--provider` checks the app's active provider and
never switches it. Standalone mode boots no plugins, installs no plugin environment and writes
its own config (language, context, output limits, compaction window and timeout come from the
harness for reproducible A/B runs); it only supports `llama_cpp`. There is no `--config-file`:
a provider with credentials runs through `--app-url`, so no credentials file is read or copied.

Output (fresh directory, never `.data`): `playtest-results.json`, `playtest-report.md`,
`app-config.json` (provider/model/api_base only) and `sessions/<id>/{state.json,debug.jsonl}`
exported through `analysis_state`/`analysis_debug`. Scenario events: `turn`, `recall_check`,
`routing_check`, `suggest`, `compact`, `restore_compaction`, `undo`.

Analysis counts journal attempts per terminal phase (`post_dispatch`, `credentials_*`,
`cancelled`), errors, transport/guard retries, prompt sizes (`input_estimate.characters`),
latency (`response.elapsed_seconds`), usage and cache tokens, operator-ontology phrases (the
core ontology scan), nested `physical_facts`, second-person prose, likely Character physical
actions, redundant Director mood writes, exact sentence duplicates and Unicode dashes. Runs
with recall/routing checks also assert session invariants and whisper-leak freedom using the
core confidentiality resolver (a public record's exposed set is its input anchor's scene).
Regex hits are candidates for manual review, not semantic proof.

## Offline analysis

- `render_transcript.py <run_dir|<root>/sessions/<id>>`: markdown screenplay from canonical state
  (names only, no routing IDs; private thoughts marked).
- `analyze_memory_run.py <run_dir> --marker X`: where a marker is lost: state, the Character
  role's own history projection recomputed per viewer, request prompts, responses.

## Prompt-cache probe (`prompt_cache_probe.py`)

```fish
uv run python tools/prompt_cache_probe.py --provider llama_cpp --data-root .data
```

Opens the runtime over the data root (stored config, provider registry, shared client, evidence
journal) and calls the configured model call: one warm request, N repeats, one early-prefix
negative control. The active provider must be the requested one. Exit 0 only when a repeat
reports cached tokens and the negative control fewer. Calls stay in
`<data root>/sessions/cache-probe-<provider>-<nonce>/debug.jsonl`. Real provider calls: explicit
authorization only.

## Plugin hub (`plugin_hub.py`)

```fish
uv run python tools/plugin_hub.py sync
uv run python tools/plugin_hub.py install dev.alex-tavern.theme-creme --version 1.0.0
```

The rebuild has no remote hub: `sync` materializes the bundled catalog's Experiences
(`plugins/`) under the data root, `install` packs and caches one curated release through the
plugin store. Nothing is activated.

## Not reconstructed

- `acceptance/` batteries, `playtests/` Python experiments and `watcher_experiment.py`: model
  experiments tied to the original Runner internals.
- `plugin_author.py`: replaced by `tools/plugins/cli.py`; the sibling hub's authoring MCP is not
  registered because it targets the original core.
- Structural singled-out-speaker and named-exclusion sweeps: the core has no owner for them yet;
  the analysis reports `None` ("did not look"), never zero.

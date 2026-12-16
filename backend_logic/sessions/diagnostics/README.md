# Owner diagnostics

Owner-only evidence operations for tools and the debug drawer. Never reader/model
material. Source anchors: `src/main.py` 756-799, `src/llm/replay.py`.

| route | logical run | locks |
| --- | --- | --- |
| `GET /session/{id}/debug_log?limit=1..1000` | `debug_log.run` | session, then journal |
| `POST /session/{id}/analysis_debug {offset>=0, limit 1..1000}` | `analysis_debug.run` | session, then journal |
| `POST /session/{id}/analysis_state` | `analysis_state.run` | session |
| `POST /session/{id}/replay {...}` | `replay.run` | session for the WHOLE experiment; journal per read/append |

All four require an existing session (404 otherwise). Source debug_log returned `[]`
for an unknown session without a session lock; here it is 404 under the session lock,
like analysis_debug, so delete cannot interleave. HTTP adapters live in
`backend_frontend/http/diagnostics.py` (replay, analysis_*) and `secondary.py`
(debug_log). Domain `ValueError`s map to 422 like the source's global handler.

`analysis_state` returns the canonical persisted encoding (`sessions.state.encode`),
including private minds/thoughts: it is protected owner evidence, never a projection.

## Replay

`replay.run(input, binding=, store=, locks=, new_operation_id=)` re-dispatches a
recorded, already-adapted request body through the UNCHANGED logical call owner
(`llm.call.run` with `Recorded`, `retries=0`), which still owns authorization,
endpoint policy, provider `verify`, evidence and failure classification.

1. HTTP captures a `ModelBinding` at entry, before the session lock.
2. Under the session lock: require the session; select the source (`source/`): the
   `occurrence`-th (Python indexing, -1 latest) `post_dispatch` line with the requested
   agent/turn from the first 1000 journal lines (more lines => refusal), or a supplied
   archive whose `payload_sha256` matches the semantic hash of its `request.body`.
3. `check_target`: captured provider, model, api_base and thinking mode must equal the
   recorded ones; old adapted bodies are never re-adapted to another provider.
4. `variant/`: optional `append_to_system`/`replace_old`/`replace_new` edit the single
   instruction message BEFORE the `"\n\nReturn only one JSON object"` schema tail and are
   written into the one body key (`messages`/`input`) equal to the recorded projection;
   `max_tokens` overrides the one unambiguous budget key and the effective budget.
5. `runs` (1..5) draws are gathered concurrently; all finish (and log, under agent
   `"{transport}-replay:{agent}"`, operation id `replay:{id}:{n}`) before any failure is
   reported as a fixed, diagnostic-free `ReplayError`.

`transport="curl"` swaps only the physical send: a replay-owned `httpx.AsyncClient`
over `replay/curl.CurlTransport` (fixed flags, config via stdin, isolated PATH, 4 MiB
bounded captures, stderr never surfaced, 300 s max-time). Client-relative recorded
endpoints are refused for curl because that client has no owner base URL.

Archive body (contract change): `{session_id, agent, turn_number, request, payload_sha256}`
where `request` is a version-1 journal `request` object. Source also carried
`provider`/`model` keys; here they are inside `request` and cannot disagree with it.

### Capability boundary: the deterministic replay server

`tools/replay_llm.py` in the original is a SEPARATE fake-provider process
(`/replay/status`, `/replay/reset`, `/replay/seek/{n}`) that serves recorded outputs to
`tools/replay_session.py`; it is not part of the application route inventory and does not
use `/session/{id}/replay`. It is not reconstructed here. Porting it means a tool that
reads this journal's version-1 lines (`request`/`response.content`) as fixtures.

### Known differences

- Provider timeout is the configured `llm_timeout_seconds` used by the logical call; the
  source additionally capped replay HTTP timeouts at 300 s (curl keeps the 300 s cap).
- Failure replies carry no redacted provider error text (source included a redacted
  `str(error)`); details remain in the sanitized journal lines of the draw.
- Replayed bodies are the SANITIZED evidence bodies: a secret-named key inside a body
  would be replayed as `[REDACTED]`. Credentials travel in headers, never in bodies.

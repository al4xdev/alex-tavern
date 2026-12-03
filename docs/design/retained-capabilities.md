# Retained capabilities: reconstruction checklist, not completion evidence

The owner authorized a real rewrite, preserving route identities and agent roles while allowing redesigned payloads, SDK and persisted contracts with consumers updated together. Retaining a path name alone does not retain a capability. Nothing in this checklist asserts implementation or behavioral equivalence.

Reference: private source snapshot `src/main.py`, SHA-256 `0bfa07ce43811c109b451a73e58b644397a81b2b746556c16ffb82432eef6c73`; read-only inventory in the original workspace `.dumps/rewrite2/http-boundary.md`. It reports 60 explicit core operations. This is a source inventory, not a runtime inventory of active plugins. Dynamic plugin routes, framework routes, static delivery and the separate replay service require their own checks.

## Core HTTP identities

These operations are pending reconstruction. Payload changes are permitted, not omission of the underlying capability. Security strengthening must be explicit and consumers updated; historical lack of a token on a GET is not a requirement to expose private data.

```text
GET    /bootstrap
POST   /session/start
POST   /session/{session_id}/turn
GET    /commands
POST   /session/{session_id}/commands/{command_name}
POST   /session/{session_id}/suggest
POST   /session/{session_id}/opening-suggestions
POST   /session/{session_id}/compact
POST   /session/{session_id}/restore_compaction
GET    /session/{session_id}/debug_log
POST   /session/{session_id}/replay
POST   /session/{session_id}/analysis_state
POST   /session/{session_id}/analysis_debug
POST   /session/{session_id}/undo
POST   /session/{session_id}/presence
POST   /session/{session_id}/presence/undo
GET    /session/{session_id}/state
GET    /session/{session_id}/avatars
GET    /session/{session_id}/avatars/{actor_id:path}
GET    /session/{session_id}/presentation/{operation}
GET    /session/{session_id}/setup
PUT    /session/{session_id}/setup
GET    /session/{session_id}/history
GET    /scenario-defaults
GET    /config
PUT    /config
GET    /presets
GET    /presets/{preset_name}
PUT    /presets/{preset_name}
DELETE /presets/{preset_name}
GET    /presets/{preset_name}/avatar
GET    /scenarios
GET    /scenarios/{name}
PUT    /scenarios/{name}
DELETE /scenarios/{name}
GET    /sessions
POST   /session/{session_id}/fork
DELETE /session/{session_id}
GET    /plugins
GET    /plugins/events
POST   /plugins/{plugin_id}/observe
GET    /plugins/{plugin_id}/config
PUT    /plugins/{plugin_id}/config
POST   /plugins/install
POST   /plugins/install-upload
POST   /plugins/inspect-upload
GET    /plugins/catalog
POST   /plugins/catalog/{plugin_id}/install
POST   /plugins/catalog/{plugin_id}/update
POST   /plugins/{plugin_id}/activate
POST   /plugins/{plugin_id}/deactivate
DELETE /plugins/{plugin_id}/installations/{version}/{sha256}
POST   /plugins/restart
GET    /plugins/assets/{plugin_id}/{relative_path:path}
GET    /experiences
GET    /experiences/assets/{relative_path:path}
PUT    /experiences/{experience_id}
POST   /experiences/{experience_id}/activate
GET    /version
GET    /health
```

Framework OpenAPI/docs/HEAD behavior depends on the pinned FastAPI version and must be exercised rather than guessed. Static mount belongs after API routes; browser assets, service worker, help and provider UI need actual consumer checks. Health liveness is not readiness or successful provider authentication.

## Semantic acceptance areas

| Area | Behavior that must be reconstructed and tested | Status |
| --- | --- | --- |
| Session start | Resolve scenario/preset/default inputs once, construct valid mind/body/personality and scene, choose controlled ownership privately, publish transaction and project output | Pending |
| Turn | Explicit input transforms, speculative proposal dependencies, serial physical admission, causal speaker queue, human handoff, planning/feedback and one commit | Pending |
| Agents | Director physical authority; character wording/intent; blind prose; public Historian; viewer-scoped perspectives and suggestions | Pending |
| Privacy | Thought/whisper/zone/appearance boundaries before prompts and output; viewer identity/reference handling; no canonical IDs or human-control markers in prompts | Pending |
| Session lifecycle | Locked reads/list/fork/delete/setup/presence/undo; complete snapshots, concurrency, malformed-record disposition, confined paths | Pending |
| Compaction | Manual/automatic preparation under proper lock, immutable checkpoint, opt-in automation, restore preserving later turns and plugin-owned namespace resolution | Pending |
| Presentation | Projection precedes transforms, fixed routing/audience/shape, retained canonical result and retry without generating again | Pending |
| Catalog/config | Immutable builtins, safe mutable scenario/preset operations, avatar types/caching, redacted network-only config and secret-preserving update | Pending |
| Providers | Strict schema preflight/local output validation, budgeted requests/streaming/auth refresh, bounded retries/cancellation, private evidence and explicit provider selection | Task134 in progress; not accepted |
| Plugins/Experiences | Exact installed identities, source vs installed snapshots, dependency order, prepare/publish and environment recovery, per-hook failure policies, activation/deactivation/restart | Pending |
| Tools/replay | Owner-authenticated mutations, request/response provenance, extracted-call replay vs deterministic provider replay separation, bounded offline adapters | Pending |
| HTTP/browser | Input/output encoding and errors, origin/token gates, deliberate private-read policy, SSE disconnect/cancellation, binary assets, browser ownership through awaits | Pending |
| Delivery | Same canonical apps/config/schema/dependencies across deployment; startup/shutdown and genuine supervisor-parent restart | Pending |
| Private data conversion | Explicit one-time offline conversion of authorized working copy only, structurally/semantically checked collection, retained read-only baseline, no runtime legacy fallback | Pending; no conversion authorized by task134 |

The old suite's count is not a new acceptance gate. Reconstruct its relevant behavioral oracles against the new contracts and add checks for observed defects; do not preserve obsolete internal imports by adding wrappers. Failure/cancellation/invalid-input paths matter alongside success.

## Domain data and evidence boundaries

New local pipeline contexts are not automatically persisted schemas. A fixed dataclass with progressive `None` fields is an execution contract, distinct from a strict current-version session codec. The persisted representation, snapshots and conversion contract need explicit design and version history before session implementation.

The private model evidence sink is not reader output, shared history or another character's memory. Redacting credentials does not make thought-containing prompts public. A logging failure after dispatch must not resend a completed provider request; task134 establishes this distinction before consumers exist.

## Deferred source-specific details

The source inventory also identifies plugin-origin OAuth endpoints and an ephemeral callback listener, as well as a separate deterministic replay server. They are not evidence that those plugins were active in the copied `.data`. Preserve the retained provider capability by explicitly updating its logical/HTTP contracts; do not activate the old installed environment to make route inventory pass.

The old roadmap84–89 remains frozen. After reconstruction, replan from84 against actual new capabilities and outstanding criteria; do not auto-close its decisions or resume its old edit queue.

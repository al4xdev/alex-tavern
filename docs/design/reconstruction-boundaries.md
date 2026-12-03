# Reconstruction boundaries

This is a new implementation under approved bootstrap task133, not a working equivalent of the old app. The owner authorized a separate directory, private data copy and contract redesign while retaining route identities, roles, capabilities and invariants. Do not use the source snapshot as an executable compatibility backend.

## Two applications

`backend_frontend` translates HTTP inputs into public logical process inputs and translates logical results into HTTP/JSON/SSE. It does not resolve scenes/presets, update sessions, apply privacy or perform plugin domain operations directly. Those responsibilities were previously mixed into HTTP handlers and must be rebuilt in their logical owners.

`backend_logic` owns processing, agents and domain effects. It has no FastAPI/Starlette/application-router imports. Public operation modules end in `run.py` and define `run`; local `Pipe.get(initial)` initializes a typed `Container`, all intermediates live in `self.container`, and `materialize` returns the output. `pipeline.py`, `container.py` and `contracts.py` separate these roles when useful. Fixed local choices stay visible as literal arguments; true runtime resources are loaded at their owner and passed explicitly, not imported as global state. A runtime object provides resources, not hundreds of methods or a mutable session singleton.

The web assets are temporarily retained at `backend_frontend/static`. Their existing wire assumptions need review alongside rewritten routes; their presence is not evidence that the application works.

## Current delivery: typed Python before logic

Under task135 the coordinator writes the complete Python skeleton for owner walkthrough: actual modules, typed contracts, Containers, method signatures and visible run compositions, with explicit stubs and separate fakes. Draft134 is deferred, not accepted as a complete implementation. Business-logic filling and parallel method assignments come after that walkthrough. The code is the blueprint, not the list below.

The scoped Python coverage includes the logical app, HTTP backend and ports of tools/plugins/replay. Browser assets are retained consumers, not proof of compatibility or a finished UI. Tests select meaningful packages/segments, including valid intermediate Containers; mocks/typechecking do not establish production behavior. Recurring names and proposals are recorded in the [vocabulary appendix](vocabulary.md).

## Capability ownerships to represent in the skeleton

1. Shared mechanisms: explicit runtime roots, atomic files, lock order, strict local schemas, structured LLM transport/evidence. No domain orchestration in these mechanisms.
2. Session state/world/visibility: one typed authority and strict codec, complete snapshots, pure audience and viewer projections. No public prompt receives canonical IDs or private state for convenience.
3. Session operations: start/read/setup/presence/fork/delete/suggest/undo/compaction as local processing packages; complete inputs resolved exactly once. Compaction preparation shared by manual and automatic paths must not reacquire an outer session lock.
4. Turn: nested input, rounds/scheduling/proposals, resolution/Director/admission/narration/characters/perspectives, planning, feedback and publication. Preserve speculative read/write dependency checks, causal order and one commit; no generic steps executor.
5. Plugin/Experience lifecycle and SDK: explicit context/failure/phase ownership, isolated preparation/publication, exact environment and package hashes. HTTP extension registration belongs to the HTTP side if retained; new contract and consumers require an explicit design, not an unproven necessity claim.
6. HTTP/browser/tools: retained route inventory, transport security, auth, errors, streaming, consumers and deployment. All real logic stays in public logical runs.

Shared contracts have one writer. Each implementation task specifies exclusive paths, public inputs/results and consumers before work is delegated. The coordinator integrates top-level runs and resolves contract changes; agents must not independently rebuild the whole Runner.

## Private copies and validation limits

`.dumps/bootstrap-receipt.json` records byte-level source/data verification. `.dumps/reference-source` and `.dumps/pre-rewrite-data` are private read-only references, and `.data` is an owner-authorized working copy. Stable hashes do not establish a transactionally consistent snapshot of a live service. No conversion has run and copied plugin environments must not be activated.

Default tests use fresh roots before collection imports and block network connections. Architecture tests establish narrow dependency/import properties, not application completeness, full safety or narrative quality. No external model/OAuth/publication is authorized merely by the presence of copied credentials.

# Input frontier: checking, session routing, required transform and audit

There are two real runs, not a whole-turn parent:

1. `check.run(Submission)` performs only the raw empty/skip rules and returns CheckedSubmission. The future public owner calls this BEFORE acquiring the session lock/loading state. Event is allowed with skip; force alone is insufficient; text is not trimmed.
2. `resolve.run(Input(state, turn_number, checked), input_filter, observer, new_operation_id)` runs UNDER that caller's lock. It confirms responding_to, validates/deduplicates audience, records raw input, awaits the required text transform, resolves force/changed fields, records effective input, then materializes.

The owner must retain the SAME lock into compaction, resolutions, publication and presentation. This child neither loads state nor acquires/releases the lock. The step is an explicit owner input, not derived from revision or silently recomputed from history here. Schema33 now defines grouped input identity/anchors and the compacted-prefix boundary; the future parent must allocate current_turn_number+1 once and capture the anchor. This child does not implement that owner.

## Typed records and deliberate internal API redesign

Submission has all source input fields, with four concrete InputTexts fields and raw routing/response candidates. CheckedSubmission proves only which process returned it; the public dataclass constructor is not a security/admission capability. Routing holds requested force, skip and an ordered tuple of known/present ActorIds. Presence validation does NOT establish physical audibility; later history append must still intersect whispers with directed eligible witnesses.

The InputFilter port returns ONLY InputTexts. Routing is separate readonly metadata in trusted InputContext; responding_to is not added to the hook payload. Source EngineInput's derived fields were always empty/unresolved during filtering and cannot be changed there; they are no longer mutable fields on the filter return. This is an intentional internal API change under the owner's authorization to rebuild owned plugins/SDK/core together, not an old EngineInput compatibility wrapper. Four texts, empty/nonempty status, requested routing and audience semantics remain preserved. A translator can use adapter-bound SDK model calls; this child itself generates no narrative.

InputContext includes private loaded state, explicit step, operation ID and routing. It is trusted in-process context, NOT a model input or sandbox. As in source, the context state is not promised immutable/copied. Each handler's VALUE must be copied/validated by the future registry adapter, with required failure journaled using sanitized metadata, without disabling the handler or retrying automatically. Cancellation bypasses that ordinary-error journal and propagates. The host additionally validates the final returned texts against its detached original baseline. No real registry/SDK adapter is implemented by the Protocol.

SubmittedObservation and EffectiveObservation are distinct typed effects. They carry session/step, four texts, requested force and skip; effective adds effective force and changed move fields. Neither adds audience/responding_to/operation_id to the source log data. Actual debug serialization/append ownership remains the observer adapter's job; the test observer is not a production fallback.

## Source ordering and failure semantics

Source: runner914–971/1513–1591; engine_io9–58/77–84; exported plugins/contracts73–81 and hooks162–194. Raw empty/skip errors precede loading. Session response/audience errors precede BOTH observations and filter invocation. Force unknown/absent becomes effective None, not an error; Narrator is valid. Controlled actor force is also valid routing metadata, NOT permission for a later parent to generate that actor's speech.

Required filter/context-ID/validation errors become conversation.BoundaryError(phase=input, operation=turn, id=None, committed=False). Raw audit evidence may already exist; committed=False means canonical narrative state was not committed by this child, not that there were no effects. Cancellation preserves its category. Observer failures remain their original errors outside the transform wrapper, and neither path retries or writes history/state. Effective observation must complete before materialize succeeds.

transformed_fields compares FINAL raw/effective strings only for speech/thought/action, in that order. Event is transformable but deliberately absent from those flags and the reader's three-field effective_input. Whitespace stays untouched; the later source history append uses truthiness, not strip, so its behavior must not be inferred from this preflight check. Event feeds explicit direction/front changes downstream, not merely a Director hint.

The shared Operation/BoundaryError now belongs to `backend_logic/conversation/contracts.py`. Reader presentation imports the same error with phase=output; its unretained-state semantics remain unchanged. No old OutputBoundaryError alias remains.

## Rehearsal and remaining global work

23cases in test_turn_input_connections use real check/load/resolve runs and only the unresolved finite state decoder plus typed filter/observer ports. They exercise meaningful raw→filtered→effective data, audience order, response linking, valid controlled/manual force and invalid-force fallback, raw/effective logging order and omission, event-only skip, whitespace, errors, cancellation, and a gated awaited filter while another same-session lock claimant waits. The actual state file and loaded canonical state remain unchanged in the normal path. Reader/error/wire consumers are rechecked too.

This does NOT prove a mounted HTTP route, a real debug journal, a multi-handler adapter, a turn transaction, physical audience enforcement, role prompts, LLM requests or retained presentation. Those owners are still missing. Fact inventories in the original local architecture-cycle/round26-input-{effects,identity}-consumers.md cover the relevant consumers. A recordless accepted resolution affects undo/checkpoints/restore/readers/fork/physical provenance/replay, so adding a lone counter or synthetic narration record is not a closed solution.

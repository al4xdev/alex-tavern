# Input frontier: checking, session routing, required transform and audit

There are two real runs, not a whole-turn parent:

1. `check.run(Submission)` performs only the raw empty/skip rules and returns CheckedSubmission. The future public owner calls this BEFORE acquiring the session lock/loading state. Event is allowed with skip; force alone is insufficient; text is not trimmed.
2. `resolve.run(Input(state, turn_number, checked), observer)` runs UNDER that caller's lock. It confirms responding_to, validates/deduplicates audience, records raw input, awaits `transform.run(texts)`, resolves force/changed fields, records effective input, then materializes.

The owner must retain the SAME lock into compaction, resolutions, publication and presentation. This child neither loads state nor acquires/releases the lock. The step is an explicit owner input, not derived from revision or silently recomputed from history here. Schema33 now defines grouped input identity/anchors and the compacted-prefix boundary; the future parent must allocate current_turn_number+1 once and capture the anchor. This child does not implement that owner.

## Typed records and deliberate internal API redesign

Submission has all source input fields, with four concrete InputTexts fields and raw routing/response candidates. CheckedSubmission proves only which process returned it; the public dataclass constructor is not a security/admission capability. Routing holds requested force, skip and an ordered tuple of known/present ActorIds. Presence validation does NOT establish physical audibility; later history append must still intersect whispers with directed eligible witnesses.

`transform.run(InputTexts) -> InputTexts` is the former `engine.input` stage (Plugins 2, docs/design/plugin-seams.md). The core returns the texts unchanged; an extension wraps it. It sees only the four texts: routing, audience and responding_to are not part of it, and the Source InputFilter/InputContext ports and their `validate_transform` check are gone (docs/design/plugins2.md section 4). A wrapper must keep each field's empty/nonempty status, because routing and records were decided from the submitted texts; the core no longer checks that.

SubmittedObservation and EffectiveObservation are distinct typed effects. They carry session/step, four texts, requested force and skip; effective adds effective force and changed move fields. Neither adds audience/responding_to/operation_id to the source log data. Actual debug serialization/append ownership remains the observer adapter's job; the test observer is not a production fallback.

## Source ordering and failure semantics

Source: runner914–971/1513–1591; engine_io9–58/77–84. Raw empty/skip errors precede loading. Session response/audience errors precede BOTH observations and the transform. Force unknown/absent becomes effective None, not an error; Narrator is valid. Controlled actor force is also valid routing metadata, NOT permission for a later parent to generate that actor's speech.

Any exception from `transform.run` becomes conversation.BoundaryError(phase=input, operation=turn, id=None, committed=False). Raw audit evidence may already exist; committed=False means canonical narrative state was not committed by this child, not that there were no effects. Cancellation preserves its category. Observer failures remain their original errors outside the transform wrapper, and neither path retries or writes history/state. Effective observation must complete before materialize succeeds.

transformed_fields compares FINAL raw/effective strings only for speech/thought/action, in that order. Event is transformable but deliberately absent from those flags and the reader's three-field effective_input. Whitespace stays untouched; the later source history append uses truthiness, not strip, so its behavior must not be inferred from this preflight check. Event feeds explicit direction/front changes downstream, not merely a Director hint.

The shared Operation/BoundaryError now belongs to `backend_logic/conversation/contracts.py`. Reader presentation imports the same error with phase=output; its unretained-state semantics remain unchanged. No old OutputBoundaryError alias remains.

## Rehearsal and remaining global work

test_turn_input_connections uses real check/load/resolve runs with a finite state decoder, a typed observer port and the transform seam replaced in place as a wrapper would. It exercises meaningful raw→transformed→effective data, audience order, response linking, valid controlled/manual force and invalid-force fallback, raw/effective logging order and omission, event-only skip, whitespace, errors, cancellation, and a gated awaited transform while another same-session lock claimant waits. The actual state file and loaded canonical state remain unchanged in the normal path. Reader/error/wire consumers are rechecked too.

This does NOT prove a mounted HTTP route, a real debug journal, a turn transaction, physical audience enforcement, role prompts, LLM requests or retained presentation. Those owners are still missing. Fact inventories in the original local architecture-cycle/round26-input-{effects,identity}-consumers.md cover the relevant consumers. A recordless accepted resolution affects undo/checkpoints/restore/readers/fork/physical provenance/replay, so adding a lone counter or synthetic narration record is not a closed solution.

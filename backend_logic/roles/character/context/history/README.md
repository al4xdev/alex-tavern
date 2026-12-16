# Character history is a projected context, not ReaderState

`run.py` declares one real chain: private view preparation → authorized history rows → actual identity label/prose children → context window → line rendering. This is the first Character context component, **not** a complete Character prompt, role execution, agency gate, suggestion operation or turn loop.

## Inputs and responsibility

Caller holds the session operation lock, supplies the current cast's name mapping and ONLY this viewer's identity ledger, plus admitted context/output budgets. No control identity, full character/body/mind maps or other viewers' memories are parameters. The canonical grouped InputHistory includes private undo anchors; selection must never inspect or compare those anchors. Its visible-row handoff contains only turn/author/content/kind/confidentiality, then projected rows contain no routing IDs.

Historical ActorId identifies the author, not current control. Own thoughts remain available even when control has since changed; other thoughts and all narration are excluded. Speech/action require a public audience, viewer membership or authorship. Explicit whisper origin produces the source confidentiality label; zone and cluster scoping do not become whisper secrecy. An invisible unknown author is not inspected; a visible unknown author fails closed rather than being rendered as an ID. Missing identity knowledge uses an anonymous PersonView, never another actor's canonical name. The actual identity projector rejects reintroduced declared IDs.

Types and lexical identity replacement are not a security sandbox or proof of the semantic truth/privacy of every word in already-authorized text. The caller's ledger selection remains a precondition. No ledger initialization, scene/perception inference, memory update or output mutation occurs here. Character history does not inherit ReaderState narration, current scene, or its roster placement policy.

## Window policy and explicit source corrections

Source `agents/character.py:432–478` filters history, applies `models.trim_history_by_tokens`, adds code-like pins, then interpolates raw content. The rewritten chain projects identity **before** windowing and rendering. Costs and anchor detection therefore depend on the viewer's text, not hidden canonical names/internal IDs. This is an intentional privacy correction, not exact-input parity for those affected cases.

A configured window uses `int(context_max * 0.7) - output_tokens` and `len(projected_content)//4` PER ROW. It selects a contiguous newest suffix; with positive budget the newest row is retained even when oversized, then selection stops at the first older overflow. Nonpositive remainder selects no suffix. None window keeps all rows. This differs from the shared LLM estimate's sum-before-division heuristic, so that owner is not reused or mislabelled as a tokenizer.

With a configured window, the last twelve projected speech/action positions matching the source code-anchor expression are merged chronologically with that suffix; thought is never pinned. Pins still apply when the remainder is nonpositive and may exceed the token budget. No arbitrary character clipping or hard total-context guarantee is introduced.

Source `rec in pinned` also admits earlier equal TurnRecords, potentially more than twelve, with equality affected by every private legacy undo/snapshot field. That dependence is deliberately removed: positions identify pins, not private record/snapshot equality. The twelve explicit pin positions remain distinct even if their text is identical. Neither current grouped record equality nor projected label equality substitutes for provenance.

## Output and verification boundary

HistoryText retains exact source line grammar, ordering, whitespace and punctuation, with `(none)` for empty history. It is observed/attributed input, not generated text to normalize, a confirmed physical outcome, or a public summary. ACTION remains an attempted action; the label does not certify execution. Body text remains attributed to its historical speaker. No state save/schema migration occurs.

Coordinator rehearsals cross these real runs, both real identity modes and actual message-wire encoding. This does not build the complete Character system/user prompt or exercise a model/role correction loop. Pending owners include present roster, witnessed/subject-bound perceptions, authorized mandates/whisper channel, viewer memory and disposition projection, alignment, provider-neutral role request/response/guards, sequential agency-safe queue and accepted-input publication. The whole-turn source graph and Character source inventory live in the original private architecture-cycle receipts; they are evidence, not alternate executable blueprints.

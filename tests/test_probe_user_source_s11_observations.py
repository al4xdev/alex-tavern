"""Actual S11 prefixes, before HISTORY; not whole-prompt/state parity.

Five goldens transcribed from actual Source segment11-result-01.json arrays
(lines 626, 1612, 2635, 4426, 7138), SHA256
 d69317ba9cf84aa8d564f5ad9cc3c4ef29771430096ae07083f7ef63691d6e81.
Final empty list element is preserved by split("\\n"), not splitlines().
No Source imports, execution, helpers or runtime paths are needed by tests.
"""

from copy import deepcopy
from pathlib import Path

import pytest
from local_capture_fakes import LocalCase, local_state, observed_owner, physical_case
from physical_capture_fakes import baseline
from probe_planning_fakes import Observer, PassThrough, submission

from backend_logic.roles.director.prompts.user.prefix import run as rendering
from backend_logic.roles.director.prompts.user.prefix.contracts import Input, UserPrefix
from backend_logic.roles.director.references.capture import run as capturing
from backend_logic.roles.director.references.capture.contracts import Input as CaptureInput
from backend_logic.roles.director.references.capture.contracts import References
from backend_logic.sessions.compaction.automatic.probe.user.forced import run as forcing
from backend_logic.sessions.compaction.automatic.probe.user.forced.contracts import ForcedProbe
from backend_logic.sessions.compaction.automatic.probe.user.prefix import run as probing
from backend_logic.sessions.turn.draft import run as drafting
from backend_logic.sessions.turn.draft.contracts import Input as DraftInput
from backend_logic.sessions.turn.draft.contracts import InputDraft
from backend_logic.sessions.turn.input.check import run as checking
from backend_logic.sessions.turn.prepare import run as preparing
from backend_logic.sessions.turn.prepare.contracts import Input as PrepareInput
from backend_logic.storage.locks import LockRegistry
from backend_logic.world.characters.contracts import ActorId


@pytest.mark.parametrize(
    ("case", "directives", "system_golden", "prefix_golden", "line_count"),
    (
        ("no-front", "", "base", "globalboth", 10),
        ("populated-control", "", "base", "localA", 11),
        ("forced-other", "", "base", "localB", 11),
        ("skip-first", "", "base", "localB", 11),
        ("enriched-no-front", "", "single", "globalabsent", 9),
        ("enriched-focused-A", "", "base", "localA", 11),
        ("mixed-focused-B", "Synthetic private direction", "mixed", "mixed", 14),
        ("populated-control", "", "base", "localA", 11),
        ("populated-control", " \t\n", "base", "localA", 11),
        ("populated-control", " \tSynthetic wrapped direction \n", "wrapped", "localA", 11),
    ),
)
async def test_actual_s11_prefix(
    case: LocalCase,
    directives: str,
    system_golden: str,
    prefix_golden: str,
    line_count: int,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    state = local_state(case)
    # The shared seed's unrelated direction is not part of these Source fixtures.
    state.narrator_directives = directives
    before = deepcopy(state)
    locks = LockRegistry()
    lock = locks.session(state.session_id)
    trace: list[str] = []
    order: list[str] = []
    drafts: list[InputDraft] = []
    products: list[ForcedProbe] = []
    snapshots: list[ForcedProbe] = []
    inputs: list[Input] = []
    prefixes: list[UserPrefix] = []
    captures: list[References] = []
    calls: list[tuple[References, str, str]] = []
    leaf_calls: list[tuple[References, str, str]] = []
    real_force, real_render = forcing.run, rendering.run
    real_public, real_capture = References.public, capturing.run

    def capture(initial: CaptureInput) -> References:
        result = real_capture(initial)
        captures.append(result)
        return result

    def force(initial: InputDraft) -> ForcedProbe:
        order.append("forced")
        drafts.append(initial)
        result = real_force(initial)
        products.append(result)
        snapshots.append(deepcopy(result))
        return result

    def public(receiver: References, identity: str) -> str:
        result = real_public(receiver, identity)
        calls.append((receiver, identity, result))
        return result

    def render(initial: Input) -> UserPrefix:
        assert lock.locked()
        order.append("prefix")
        inputs.append(initial)
        start = len(calls)
        result = real_render(initial)
        leaf_calls.extend(calls[start:])
        prefixes.append(result)
        return result

    monkeypatch.setattr(forcing, "run", force)
    monkeypatch.setattr(rendering, "run", render)
    monkeypatch.setattr(capturing, "run", capture)
    monkeypatch.setattr(References, "public", public)
    async with lock:
        initial = await preparing.run(
            PrepareInput(state, checking.run(submission(baseline(physical_case(case))))),
            input_filter=PassThrough(locks, trace),
            observer=Observer(locks, trace),
            new_operation_id=lambda: "synthetic-s11-observation",
        )
        draft = drafting.run(DraftInput(initial, None))
        draft_before = deepcopy(draft)
        anchor, move = draft.anchor, draft.move
        result = probing.run(draft)
        assert order == ["forced", "prefix"]
        assert len(drafts) == len(inputs) == len(products) == 1
        assert drafts[0] is draft and result.forced is products[0]
        assert result.prefix is prefixes[0]
        prepared = result.forced.prepared
        handed = inputs[0]
        local = prepared.system.captured.local
        assert handed.characters is draft.state.characters
        assert handed.scene is draft.state.scene
        assert handed.references is prepared.context.references
        assert handed.local_actors is (None if local is None else local.actors)
        assert handed.story_summary == prepared.context.story_summary
        assert handed.references is captures[-1] and captures[-1] is not captures[-2]
        assert len(captures) == (4 if observed_owner(case) is None else 5)
        assert len(leaf_calls) == 2
        for (receiver, identity, name), (actor_id, canonical) in zip(
            leaf_calls, handed.references.actors, strict=True
        ):
            assert receiver is handed.references and identity is actor_id and name is canonical
        assert [identity for _, identity, _ in leaf_calls] == [ActorId("C1"), ActorId("C2")]
        assert result.forced.forced.public_reference == (
            "Synthetic Bo" if case in {"forced-other", "mixed-focused-B"} else None
        )
        if case == "populated-control":
            assert prepared.system.captured.planning.focus_actor == ActorId("C1")
            assert move.effective_force_speaker is None
        fixtures = Path(__file__).parent / "fixtures"
        assert prepared.system.system == (
            fixtures / "director_system_s8" / f"{system_golden}.txt"
        ).read_text(encoding="utf-8")
        expected = (
            (fixtures / "director_user_s11" / f"{prefix_golden}.txt")
            .read_text(encoding="utf-8")
            .split("\n")
        )
        assert result.prefix.lines == expected and len(expected) == line_count
        assert result.prefix.lines[-1] == "" and "HISTORY:" not in result.prefix.lines
        assert products == snapshots
        assert state == before and draft == draft_before
        assert draft.anchor is anchor and draft.move is move
        assert lock.locked() and trace == ["submitted", "filter", "effective"]
    assert not lock.locked() and locks.session(state.session_id) is lock

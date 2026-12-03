"""Actual locked S8 system composition against frozen Source returns.

Not whole Source/D or full-message parity: D uses stable ActorId, whole-input
anchors, clock9 rather than Source0; mixed excluded absence is input3/prefix2
rather than Source input4/prefix3. No Source execution or production render fake.
"""

from copy import deepcopy
from pathlib import Path

import pytest
from local_capture_fakes import (
    LocalCase,
    local_state,
    observed_contents,
    observed_owner,
    physical_case,
)
from physical_capture_fakes import baseline, observed_physical
from probe_planning_fakes import Observer, PassThrough, submission

from backend_logic.roles.director.prompts.system import run as rendering
from backend_logic.roles.director.prompts.system.contracts import Input as RoleInput
from backend_logic.roles.director.references.capture import run as references
from backend_logic.roles.director.references.capture.contracts import Input as ReferenceInput
from backend_logic.roles.director.references.capture.contracts import References
from backend_logic.sessions.compaction.automatic.probe.capture import run as capturing
from backend_logic.sessions.compaction.automatic.probe.capture.contracts import CapturedProbe
from backend_logic.sessions.compaction.automatic.probe.system import run as probing
from backend_logic.sessions.turn.draft import run as drafting
from backend_logic.sessions.turn.draft.contracts import Input as DraftInput
from backend_logic.sessions.turn.draft.contracts import InputDraft
from backend_logic.sessions.turn.input.check import run as checking
from backend_logic.sessions.turn.prepare import run as preparing
from backend_logic.sessions.turn.prepare.contracts import Input as PrepareInput
from backend_logic.storage.locks import LockRegistry
from backend_logic.world.characters.contracts import ActorId


@pytest.mark.parametrize(
    ("case", "directives", "golden"),
    (
        ("no-front", None, "base"),
        ("populated-control", None, "base"),
        ("forced-other", None, "base"),
        ("skip-first", None, "base"),
        ("enriched-no-front", None, "single"),
        ("enriched-focused-A", None, "base"),
        ("mixed-focused-B", None, "mixed"),
        ("populated-control", "", "base"),
        ("populated-control", " \t\n", "base"),
        ("populated-control", " \tSynthetic wrapped direction \n", "wrapped"),
    ),
)
async def test_actual_s8_system_probe(
    case: LocalCase, directives: str | None, golden: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    state = local_state(case)
    # S7 did not observe system text: its generic state seed has unrelated
    # directives. Bind the frozen S8 input without editing the shared S7 fixture.
    state.narrator_directives = "Synthetic private direction" if case == "mixed-focused-B" else ""
    if directives is not None:
        state.narrator_directives = directives
    state.history.validate()
    before = deepcopy(state)
    locks = LockRegistry()
    lock = locks.session(state.session_id)
    trace: list[str] = []
    calls: list[str] = []
    captures: list[CapturedProbe] = []
    refs: list[References] = []
    inputs: list[RoleInput] = []
    systems: list[str] = []
    real_capture, real_refs, real_render = capturing.run, references.run, rendering.run
    async with lock:
        checked = checking.run(submission(baseline(physical_case(case))))
        checked_before = deepcopy(checked)
        prepared = await preparing.run(
            PrepareInput(state, checked),
            input_filter=PassThrough(locks, trace),
            observer=Observer(locks, trace),
            new_operation_id=lambda: "synthetic-s8-observation",
        )
        prepared_before = deepcopy(prepared)
        draft = drafting.run(DraftInput(prepared, None))
        draft_before = deepcopy(draft)

        def capture(candidate: InputDraft) -> CapturedProbe:
            assert candidate is draft and lock.locked()
            product = real_capture(candidate)
            captures.append(product)
            calls.append("captured")
            return product

        def capture_refs(candidate: ReferenceInput) -> References:
            assert candidate.characters is draft.state.characters
            assert candidate.scene is draft.state.scene and lock.locked()
            product = real_refs(candidate)
            refs.append(product)
            calls.append("references")
            return product

        def render(candidate: RoleInput) -> str:
            assert lock.locked()
            inputs.append(candidate)
            calls.append("system")
            product = real_render(candidate)
            systems.append(product)
            return product

        monkeypatch.setattr(capturing, "run", capture)
        monkeypatch.setattr(references, "run", capture_refs)
        monkeypatch.setattr(rendering, "run", render)
        actual = probing.run(draft)
        expected = (
            Path(__file__).parent / "fixtures/director_system_s8" / f"{golden}.txt"
        ).read_bytes()
        assert actual.system.encode("utf-8") == expected
        assert len(captures) == len(inputs) == len(systems) == 1
        assert actual.captured is captures[0] and actual.system is systems[0]
        assert calls[-3:] == ["captured", "references", "system"]
        assert len(refs) == (3 if observed_owner(case) is None else 4)
        names = (
            ("Synthetic Ada",) if case == "enriched-no-front" else ("Synthetic Ada", "Synthetic Bo")
        )
        assert inputs[0] == RoleInput(names, state.narrator_directives)
        assert tuple(refs[-1].public(identity) for identity in refs[-1].present) == names
        assert actual.captured.physical == observed_physical(physical_case(case))
        if observed_owner(case) is None:
            assert actual.captured.local is None
        else:
            assert actual.captured.local is not None
            assert len(actual.captured.local.actors) == 1
            assert tuple(
                row.record.content for row in actual.captured.local.history
            ) == observed_contents(case)
            assert all(row.before.narrative_tick == 9 for row in actual.captured.local.history)
        if case == "mixed-focused-B":
            assert actual.captured.local is not None
            assert actual.captured.local.history[6].record.speaker == ActorId("C1")
            expected_turns: tuple[int, ...] = (4, 4, 4, 4, 4, 4, 4, 5)
            assert tuple(row.turn_number for row in actual.captured.local.history) == expected_turns
        assert trace == ["submitted", "filter", "effective"]
        assert state == before and checked == checked_before
        assert prepared == prepared_before and draft == draft_before
        assert locks.session(state.session_id) is lock and lock.locked()
    assert locks.session(state.session_id) is lock and not lock.locked()

"""S10 composition rehearsal; only the unfinished resolver is a typed fake."""

from copy import deepcopy
from pathlib import Path
from typing import Literal, Self

import pytest
from local_capture_fakes import LocalCase, local_state, observed_owner, physical_case
from physical_capture_fakes import baseline
from probe_planning_fakes import Observer, PassThrough, submission

from backend_logic.roles.director.references.capture import run as capturing
from backend_logic.roles.director.references.capture.contracts import Input as ReferenceInput
from backend_logic.roles.director.references.capture.contracts import References
from backend_logic.roles.director.references.forced import run as forcing
from backend_logic.roles.director.references.forced.contracts import ForcedReference
from backend_logic.roles.director.references.forced.contracts import Input as ForcedInput
from backend_logic.roles.director.references.forced.pipeline import Pipe as ForcedPipe
from backend_logic.sessions.compaction.automatic.probe.user.forced import run as probing
from backend_logic.sessions.compaction.automatic.probe.user.forced.pipeline import Pipe as ProbePipe
from backend_logic.sessions.compaction.automatic.probe.user.prepare import run as preparing_user
from backend_logic.sessions.compaction.automatic.probe.user.prepare.contracts import PreparedProbe
from backend_logic.sessions.turn.draft import run as drafting
from backend_logic.sessions.turn.draft.contracts import Input as DraftInput
from backend_logic.sessions.turn.draft.contracts import InputDraft
from backend_logic.sessions.turn.input.check import run as checking
from backend_logic.sessions.turn.prepare import run as preparing
from backend_logic.sessions.turn.prepare.contracts import Input as PrepareInput
from backend_logic.storage.locks import LockRegistry


class LeafError(RuntimeError):
    pass


@pytest.mark.parametrize(
    ("case", "directives", "golden", "failure"),
    (
        ("no-front", "", "base", None),
        ("populated-control", "", "base", None),
        ("forced-other", "", "base", None),
        ("skip-first", "", "base", None),
        ("enriched-no-front", "", "single", None),
        ("enriched-focused-A", "", "base", None),
        ("mixed-focused-B", "Synthetic private direction", "mixed", None),
        ("populated-control", "", "base", None),
        ("populated-control", " \t\n", "base", None),
        ("populated-control", " \tSynthetic wrapped direction \n", "wrapped", None),
        ("no-front", "", "base", "prepare"),
        ("populated-control", "", "base", "resolve"),
    ),
)
async def test_single_draft_and_actual_preparation(
    case: LocalCase,
    directives: str,
    golden: str,
    failure: Literal["prepare", "resolve"] | None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[str] = []
    inputs: list[InputDraft] = []
    prepared: list[PreparedProbe] = []
    snapshots: list[PreparedProbe] = []
    captures: list[References] = []
    selections: list[ForcedInput] = []
    products: list[ForcedReference] = []
    real_prepare, real_capture = preparing_user.run, capturing.run

    def capture(initial: ReferenceInput) -> References:
        result = real_capture(initial)
        captures.append(result)
        return result

    def prepare(initial: InputDraft) -> PreparedProbe:
        calls.append("prepare")
        inputs.append(initial)
        if failure == "prepare":
            raise LeafError("prepare")
        result = real_prepare(initial)
        prepared.append(result)
        snapshots.append(deepcopy(result))
        return result

    class FakeForced(ForcedPipe):
        def resolve(self) -> Self:
            initial = self.container.input
            assert initial is not None
            calls.append("resolve")
            selections.append(initial)
            assert initial.references is prepared[0].context.references
            if failure == "resolve":
                raise LeafError("resolve")
            # Deliberately marked fake output proves transport, not Source behavior.
            value: str | None = initial.identity
            if value is not None and value != "Narrator":
                value = "rehearsed:" + initial.references.public(value)
            self.container.forced = ForcedReference(value)
            products.append(self.container.forced)
            return self

    monkeypatch.setattr(capturing, "run", capture)
    monkeypatch.setattr(preparing_user, "run", prepare)
    monkeypatch.setattr(forcing, "Pipe", FakeForced)
    state = local_state(case)
    state.narrator_directives = directives
    state.history.validate()
    before = deepcopy(state)
    locks = LockRegistry()
    lock = locks.session(state.session_id)
    trace: list[str] = []
    async with lock:
        initial = await preparing.run(
            PrepareInput(state, checking.run(submission(baseline(physical_case(case))))),
            input_filter=PassThrough(locks, trace),
            observer=Observer(locks, trace),
            new_operation_id=lambda: "synthetic-s10-rehearsal",
        )
        draft = drafting.run(DraftInput(initial, None))
        draft_before = deepcopy(draft)
        if failure is not None:
            with pytest.raises(LeafError, match=failure):
                probing.run(draft)
            assert not products
        else:
            result = probing.run(draft)
            assert result.prepared is prepared[0] and result.forced is products[0]
            assert selections[0].identity is draft.move.effective_force_speaker
            assert selections[0].references is captures[-1]
            assert selections[0].references is not captures[-2]
            assert len(captures) == (4 if observed_owner(case) is None else 5)
            expected = (
                "rehearsed:Synthetic Bo" if case in {"forced-other", "mixed-focused-B"} else None
            )
            assert result.forced.public_reference == expected
            if case == "populated-control":
                assert result.prepared.system.captured.planning.focus_actor is not None
                assert result.forced.public_reference is None
            fixture = Path(__file__).parent / "fixtures" / "director_system_s8" / f"{golden}.txt"
            assert result.prepared.system.system == fixture.read_text(encoding="utf-8")
        assert inputs == [draft] and inputs[0] is draft
        assert calls == (["prepare"] if failure == "prepare" else ["prepare", "resolve"])
        assert prepared == snapshots
        assert state == before and draft == draft_before and lock.locked()
        assert trace == ["submitted", "filter", "effective"]
    assert not lock.locked()


def test_incomplete_composition_guards_and_resolved_none() -> None:
    pipe = ProbePipe()
    with pytest.raises(RuntimeError, match="isolated input draft"):
        pipe.prepare_user()
    with pytest.raises(RuntimeError, match="actual prepared probe"):
        pipe.resolve_forced()
    with pytest.raises(RuntimeError, match="has not completed"):
        pipe.materialize()
    role = ForcedPipe()
    with pytest.raises(RuntimeError, match="has not been resolved"):
        role.materialize()
    valid_none = ForcedReference(None)
    role.container.forced = valid_none
    assert role.materialize() is valid_none

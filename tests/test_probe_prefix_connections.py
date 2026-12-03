"""S11 wiring rehearsal: real S10, only the unfinished prefix leaf is fake."""

from copy import deepcopy
from pathlib import Path
from typing import Literal, Self

import pytest
from local_capture_fakes import LocalCase, local_state, physical_case
from physical_capture_fakes import baseline
from probe_planning_fakes import Observer, PassThrough, submission

from backend_logic.roles.director.prompts.user.prefix import run as rendering
from backend_logic.roles.director.prompts.user.prefix.contracts import Input, UserPrefix
from backend_logic.roles.director.prompts.user.prefix.pipeline import Pipe as RolePipe
from backend_logic.sessions.compaction.automatic.probe.user.forced import run as forcing
from backend_logic.sessions.compaction.automatic.probe.user.forced.contracts import ForcedProbe
from backend_logic.sessions.compaction.automatic.probe.user.prefix import run as probing
from backend_logic.sessions.compaction.automatic.probe.user.prefix.pipeline import Pipe as ProbePipe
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
        ("no-front", "", "base", "forced"),
        ("populated-control", "", "base", "prefix"),
    ),
)
async def test_connected_prefix_rehearsal(
    case: LocalCase,
    directives: str,
    golden: str,
    failure: Literal["forced", "prefix"] | None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[str] = []
    drafts: list[InputDraft] = []
    forced: list[ForcedProbe] = []
    snapshots: list[ForcedProbe] = []
    inputs: list[Input] = []
    products: list[UserPrefix] = []
    real_force = forcing.run

    def force(initial: InputDraft) -> ForcedProbe:
        calls.append("forced")
        drafts.append(initial)
        if failure == "forced":
            raise LeafError("forced")
        result = real_force(initial)
        forced.append(result)
        snapshots.append(deepcopy(result))
        return result

    class FakePrefix(RolePipe):
        def select_characters(self) -> Self:
            initial = self.container.input
            assert initial is not None
            calls.append("select")
            inputs.append(initial)
            if failure == "prefix":
                raise LeafError("prefix")
            self.container.lines = [
                "rehearsed:names=" + ",".join(name for _, name in initial.references.actors)
            ]
            self.container.stage = "selected"
            return self

        def render_present(self) -> Self:
            initial = self.container.input
            assert initial is not None and self.container.lines is not None
            calls.append("present")
            self.container.lines.append(
                "rehearsed:scope=" + ("global" if initial.local_actors is None else "local")
            )
            self.container.stage = "present"
            return self

        def render_absent(self) -> Self:
            calls.append("absent")
            self.container.stage = "absent"
            return self

        def render_summary(self) -> Self:
            initial = self.container.input
            assert initial is not None and self.container.lines is not None
            calls.append("summary")
            self.container.lines.append("rehearsed:summary=" + initial.story_summary)
            self.container.stage = "summary"
            products.append(UserPrefix(self.container.lines))
            return self

    monkeypatch.setattr(forcing, "run", force)
    monkeypatch.setattr(rendering, "Pipe", FakePrefix)
    state = local_state(case)
    state.narrator_directives = directives
    before = deepcopy(state)
    locks = LockRegistry()
    lock = locks.session(state.session_id)
    trace: list[str] = []
    async with lock:
        initial = await preparing.run(
            PrepareInput(state, checking.run(submission(baseline(physical_case(case))))),
            input_filter=PassThrough(locks, trace),
            observer=Observer(locks, trace),
            new_operation_id=lambda: "synthetic-s11-rehearsal",
        )
        draft = drafting.run(DraftInput(initial, None))
        draft_before = deepcopy(draft)
        if failure is not None:
            with pytest.raises(LeafError, match=failure):
                probing.run(draft)
            assert not products
            assert calls == (["forced"] if failure == "forced" else ["forced", "select"])
        else:
            result = probing.run(draft)
            assert calls == ["forced", "select", "present", "absent", "summary"]
            assert result.forced is forced[0]
            assert result.prefix.lines is products[0].lines
            handed = inputs[0]
            prepared = forced[0].prepared
            local = prepared.system.captured.local
            assert handed.characters is draft.state.characters
            assert handed.scene is draft.state.scene
            assert handed.references is prepared.context.references
            assert handed.local_actors is (None if local is None else local.actors)
            assert handed.story_summary == prepared.context.story_summary
            assert result.prefix.lines == [
                "rehearsed:names=Synthetic Ada,Synthetic Bo",
                "rehearsed:scope=" + ("global" if local is None else "local"),
                "rehearsed:summary=" + prepared.context.story_summary,
            ]
            assert result.forced.forced.public_reference == (
                "Synthetic Bo" if case in {"forced-other", "mixed-focused-B"} else None
            )
            fixture = Path(__file__).parent / "fixtures" / "director_system_s8" / f"{golden}.txt"
            assert prepared.system.system == fixture.read_text(encoding="utf-8")
        assert drafts == [draft] and drafts[0] is draft
        assert forced == snapshots
        assert state == before and draft == draft_before and lock.locked()
        assert trace == ["submitted", "filter", "effective"]
    assert not lock.locked()


def test_incomplete_prefix_compositions() -> None:
    pipe = ProbePipe()
    with pytest.raises(RuntimeError, match="isolated input draft"):
        pipe.prepare_forced()
    with pytest.raises(RuntimeError, match="actual forced probe"):
        pipe.render_prefix()
    with pytest.raises(RuntimeError, match="has not completed"):
        pipe.materialize()
    role = RolePipe()
    with pytest.raises(RuntimeError, match="has not completed"):
        role.materialize()
    role.container.lines = ["partial"]
    with pytest.raises(RuntimeError, match="has not completed"):
        role.materialize()

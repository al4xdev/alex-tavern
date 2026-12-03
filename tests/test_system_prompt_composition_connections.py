"""Connection rehearsal only: synthetic template leaves, real capture and References."""

from collections.abc import Callable
from copy import deepcopy
from typing import Literal, Self

import pytest
from local_capture_fakes import LocalCase, local_state, observed_owner, physical_case
from physical_capture_fakes import baseline
from probe_planning_fakes import Observer, PassThrough, submission

from backend_logic.roles.director.prompts.system import run as rendering
from backend_logic.roles.director.prompts.system.contracts import Input
from backend_logic.roles.director.prompts.system.pipeline import Pipe as RenderPipe
from backend_logic.roles.director.references.capture import run as references
from backend_logic.roles.director.references.capture.contracts import Input as ReferenceInput
from backend_logic.roles.director.references.capture.contracts import References
from backend_logic.sessions.compaction.automatic.probe.capture import run as capturing
from backend_logic.sessions.compaction.automatic.probe.capture.contracts import CapturedProbe
from backend_logic.sessions.compaction.automatic.probe.system import run as probing
from backend_logic.sessions.compaction.automatic.probe.system.pipeline import Pipe as ProbePipe
from backend_logic.sessions.turn.draft import run as drafting
from backend_logic.sessions.turn.draft.contracts import Input as DraftInput
from backend_logic.sessions.turn.draft.contracts import InputDraft
from backend_logic.sessions.turn.input.check import run as checking
from backend_logic.sessions.turn.prepare import run as preparing
from backend_logic.sessions.turn.prepare.contracts import Input as PrepareInput
from backend_logic.storage.locks import LockRegistry

type Stage = Literal["join", "open", "directives", "closing"]


def rehearsal_pipe(
    calls: list[str], inputs: list[Input], failure: Stage | None = None
) -> type[RenderPipe]:
    class FakePipe(RenderPipe):
        def record(self, stage: Stage) -> None:
            calls.append(stage)
            if stage == failure:
                raise RuntimeError("synthetic " + stage)

        def join_names(self) -> Self:
            self.record("join")
            assert self.container.input is not None
            inputs.append(self.container.input)
            self.container.speakers = ", ".join(self.container.input.present_names)
            return self

        def open_prompt(self) -> Self:
            self.record("open")
            assert self.container.speakers is not None
            self.container.prompt = "<head>" + self.container.speakers
            return self

        def append_directives(self) -> Self:
            self.record("directives")
            assert self.container.input is not None and self.container.prompt is not None
            self.container.directives = self.container.input.narrator_directives.strip()
            if self.container.directives:
                self.container.prompt += "<directive>" + self.container.directives
            return self

        def append_closing_rules(self) -> Self:
            self.record("closing")
            assert self.container.prompt is not None and self.container.directives is not None
            self.container.prompt += "<closing>"
            self.container.complete = True
            return self

    return FakePipe


@pytest.mark.parametrize(
    "case",
    (
        "no-front",
        "populated-control",
        "forced-other",
        "skip-first",
        "enriched-no-front",
        "enriched-focused-A",
        "mixed-focused-B",
    ),
)
@pytest.mark.parametrize("directives", ("", " \t\n", " \tSynthetic direction \n"))
async def test_connected_system_prefix(
    case: LocalCase,
    directives: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    state = local_state(case)
    state.narrator_directives = directives
    state.scene.present_characters.reverse()
    before = deepcopy(state)
    locks = LockRegistry()
    lock = locks.session(state.session_id)
    trace: list[str] = []
    calls: list[str] = []
    inputs: list[Input] = []
    refs: list[References] = []
    captures: list[CapturedProbe] = []
    projected: list[tuple[str, ...]] = []
    real_project = ProbePipe.project_present
    real_refs, real_capture = references.run, capturing.run
    monkeypatch.setattr(rendering, "Pipe", rehearsal_pipe(calls, inputs))
    async with lock:
        checked = checking.run(submission(baseline(physical_case(case))))
        prepared = await preparing.run(
            PrepareInput(state, checked),
            input_filter=PassThrough(locks, trace),
            observer=Observer(locks, trace),
            new_operation_id=lambda: "synthetic-s8-rehearsal",
        )
        draft = drafting.run(DraftInput(prepared, None))
        draft_before = deepcopy(draft)

        def capture(candidate: InputDraft) -> CapturedProbe:
            assert candidate is draft and lock.locked()
            result = real_capture(candidate)
            captures.append(result)
            calls.append("captured")
            return result

        def capture_refs(candidate: ReferenceInput) -> References:
            assert candidate.characters is draft.state.characters
            assert candidate.scene is draft.state.scene and lock.locked()
            result = real_refs(candidate)
            refs.append(result)
            calls.append("references")
            return result

        def project(pipe: ProbePipe) -> ProbePipe:
            assert pipe.container.references is refs[-1]
            result = real_project(pipe)
            assert result is pipe and pipe.container.present_names is not None
            projected.append(pipe.container.present_names)
            return result

        monkeypatch.setattr(capturing, "run", capture)
        monkeypatch.setattr(references, "run", capture_refs)
        monkeypatch.setattr(ProbePipe, "project_present", project)
        result = probing.run(draft)
        assert result.captured is captures[0] and len(captures) == 1
        assert len(refs) == (3 if observed_owner(case) is None else 4)
        assert calls[-6:] == ["captured", "references", "join", "open", "directives", "closing"]
        names = tuple(refs[-1].public(identity) for identity in refs[-1].present)
        assert len(inputs) == 1 and inputs[0] == Input(names, directives)
        assert len(projected) == 1 and inputs[0].present_names is projected[0]
        assert inputs[0].narrator_directives is draft.state.narrator_directives
        assert names == tuple(
            c.mind.name for i, c in state.characters.items() if i in state.scene.present_characters
        )
        expected = "<head>" + ", ".join(names)
        if directives.strip():
            expected += "<directive>" + directives.strip()
        assert result.system == expected + "<closing>"
        assert draft == draft_before and state == before and lock.locked()
    assert not lock.locked()


@pytest.mark.parametrize("failure", ("join", "open", "directives", "closing"))
def test_leaf_failure_stops_actual_render_run(
    failure: Stage, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[str] = []
    inputs: list[Input] = []
    monkeypatch.setattr(rendering, "Pipe", rehearsal_pipe(calls, inputs, failure))
    with pytest.raises(RuntimeError, match="synthetic " + failure):
        rendering.run(Input(("Synthetic Ada", "Synthetic Bo"), " synthetic "))
    stages = ["join", "open", "directives", "closing"]
    assert calls == stages[: stages.index(failure) + 1]


def test_incomplete_outputs_fail_explicitly() -> None:
    with pytest.raises(RuntimeError, match="has not completed"):
        RenderPipe.get(Input((), "")).materialize()
    with pytest.raises(RuntimeError, match="has not completed"):
        ProbePipe().materialize()


@pytest.mark.parametrize(
    "stage",
    (
        ProbePipe.capture_probe,
        ProbePipe.capture_references,
        ProbePipe.project_present,
        ProbePipe.render_system,
    ),
)
def test_upper_stage_rejects_missing_handoff(stage: Callable[[ProbePipe], ProbePipe]) -> None:
    with pytest.raises(RuntimeError):
        stage(ProbePipe())


@pytest.mark.parametrize("failure", ("capture", "references", "render"))
async def test_upper_child_failure_preserves_draft_and_stops(
    failure: Literal["capture", "references", "render"],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Inject a child failure, not an invalid canonical fixture disguised as admitted.
    state = local_state("populated-control")
    before = deepcopy(state)
    locks = LockRegistry()
    lock = locks.session(state.session_id)
    trace: list[str] = []
    calls: list[str] = []
    completed: list[CapturedProbe] = []
    real_capture, real_refs = capturing.run, references.run
    async with lock:
        prepared = await preparing.run(
            PrepareInput(
                state, checking.run(submission(baseline(physical_case("populated-control"))))
            ),
            input_filter=PassThrough(locks, trace),
            observer=Observer(locks, trace),
            new_operation_id=lambda: "synthetic-s8-failure",
        )
        draft = drafting.run(DraftInput(prepared, None))
        draft_before = deepcopy(draft)

        def capture(candidate: InputDraft) -> CapturedProbe:
            assert candidate is draft and lock.locked()
            calls.append("capture")
            if failure == "capture":
                raise RuntimeError("synthetic capture")
            result = real_capture(candidate)
            completed.append(result)
            return result

        def capture_refs(candidate: ReferenceInput) -> References:
            assert candidate.characters is draft.state.characters and lock.locked()
            if completed:
                calls.append("references")
                if failure == "references":
                    raise RuntimeError("synthetic references")
            return real_refs(candidate)

        def render(candidate: Input) -> str:
            assert lock.locked() and completed
            assert candidate.present_names == ("Synthetic Ada", "Synthetic Bo")
            calls.append("render")
            raise RuntimeError("synthetic render")

        monkeypatch.setattr(capturing, "run", capture)
        monkeypatch.setattr(references, "run", capture_refs)
        monkeypatch.setattr(rendering, "run", render)
        with pytest.raises(RuntimeError, match="synthetic " + failure):
            probing.run(draft)
        expected = ["capture", "references", "render"]
        assert calls == expected[: expected.index(failure) + 1]
        assert draft == draft_before and state == before and lock.locked()
    assert not lock.locked()

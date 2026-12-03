"""S9 wiring rehearsal: actual prefix/runs/validation, typed unfinished-leaf fakes."""

from copy import deepcopy
from typing import Literal, Self

import pytest
from local_capture_fakes import LocalCase, local_state, observed_owner, physical_case
from physical_capture_fakes import baseline
from probe_planning_fakes import Observer, PassThrough, submission

from backend_logic.roles.director.local.window.unbounded import run as windowing
from backend_logic.roles.director.local.window.unbounded.pipeline import Pipe as WindowPipe
from backend_logic.roles.director.prompts.user.prepare import run as preparing_user
from backend_logic.roles.director.prompts.user.prepare.contracts import (
    GlobalHistory,
    LocalHistory,
    PreparedContext,
)
from backend_logic.roles.director.prompts.user.prepare.contracts import Input as RoleInput
from backend_logic.roles.director.prompts.user.prepare.pipeline import Pipe as PreparationPipe
from backend_logic.roles.director.references.capture import run as references
from backend_logic.roles.director.references.capture.contracts import Input as ReferenceInput
from backend_logic.roles.director.references.capture.contracts import References
from backend_logic.roles.director.references.history.validate import run as validating
from backend_logic.roles.director.references.history.validate.contracts import Input as HistoryInput
from backend_logic.roles.director.references.history.validate.pipeline import Pipe as HistoryPipe
from backend_logic.sessions.compaction.automatic.probe.system import run as system
from backend_logic.sessions.compaction.automatic.probe.system.contracts import SystemProbe
from backend_logic.sessions.compaction.automatic.probe.user.prepare import run as probing
from backend_logic.sessions.compaction.automatic.probe.user.prepare.pipeline import (
    Pipe as ProbePipe,
)
from backend_logic.sessions.turn.draft import run as drafting
from backend_logic.sessions.turn.draft.contracts import Input as DraftInput
from backend_logic.sessions.turn.draft.contracts import InputDraft
from backend_logic.sessions.turn.input.check import run as checking
from backend_logic.sessions.turn.prepare import run as preparing
from backend_logic.sessions.turn.prepare.contracts import Input as PrepareInput
from backend_logic.storage.locks import LockRegistry

type Stage = Literal[
    "system", "references", "history", "owner", "copy-history", "retain-events", "global", "local"
]


class LeafError(RuntimeError):
    pass


@pytest.mark.parametrize(
    ("case", "failure", "empty_history"),
    (
        ("no-front", None, False),
        ("populated-control", None, False),
        ("forced-other", None, False),
        ("skip-first", None, False),
        ("enriched-no-front", None, False),
        ("enriched-focused-A", None, False),
        ("mixed-focused-B", None, False),
        ("skip-first", None, True),
        ("no-front", "system", False),
        ("no-front", "references", False),
        ("no-front", "history", False),
        ("no-front", "global", False),
        ("populated-control", "system", False),
        ("populated-control", "references", False),
        ("populated-control", "history", False),
        ("populated-control", "owner", False),
        ("populated-control", "copy-history", False),
        ("populated-control", "retain-events", False),
        ("populated-control", "local", False),
    ),
)
async def test_actual_preparation_runs_with_typed_leaf_fakes(
    case: LocalCase,
    failure: Stage | None,
    empty_history: bool,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[Stage] = []
    validations: list[HistoryInput] = []
    refs: list[References] = []
    windows: list[WindowPipe] = []
    role_inputs: list[RoleInput] = []
    systems: list[SystemProbe] = []
    contexts: list[PreparedContext] = []

    def hit(stage: Stage, *, eligible: bool = True) -> None:
        calls.append(stage)
        if eligible and failure == stage:
            raise LeafError(stage)

    class FakeWindow(WindowPipe):
        def copy_history(self) -> Self:
            assert self.container.input is not None
            hit("copy-history")
            self.container.history = list(self.container.input.history)
            windows.append(self)
            return self

        def retain_events(self) -> Self:
            assert self.container.input is not None and self.container.history is not None
            hit("retain-events")
            self.container.event_lines = self.container.input.event_lines
            return self

    class FakePreparation(PreparationPipe):
        def prepare_global(self) -> Self:
            initial = self.container.input
            assert initial is not None and initial.local is None and self.container.history_checked
            assert initial.physical is None or initial.physical.owner_front_id is None
            hit("global")
            self.container.history = GlobalHistory(initial.history)
            self.container.event_lines = ()
            self.container.story_summary = initial.story_summary
            self.container.direction_lines = initial.direction_lines
            self.container.prepared = True
            return self

        def validate_owner(self) -> Self:
            initial = self.container.input
            assert (
                initial is not None and initial.local is not None and initial.physical is not None
            )
            assert self.container.history_checked
            assert initial.local.owner_front_id == initial.physical.owner_front_id
            hit("owner")
            self.container.owner_checked = True
            return self

        def prepare_local(self) -> Self:
            initial, window = self.container.input, self.container.window
            assert initial is not None and initial.local is not None and window is not None
            assert self.container.owner_checked
            hit("local")
            self.container.history = LocalHistory(window.history)
            self.container.event_lines = window.event_lines
            self.container.story_summary = initial.local.public_story_summary
            self.container.direction_lines = initial.local.planning_lines
            self.container.prepared = True
            return self

    real_refs, real_validate = references.run, validating.run
    real_system, real_prepare = system.run, preparing_user.run

    def capture(initial: ReferenceInput) -> References:
        if role_inputs:
            hit("references")
        product = real_refs(initial)
        refs.append(product)
        return product

    def validate(initial: HistoryInput) -> None:
        # Local capture also validates: only inject the error at the NEW boundary.
        hit("history", eligible=bool(role_inputs))
        validations.append(initial)
        real_validate(initial)

    def render(initial: InputDraft) -> SystemProbe:
        hit("system")
        product = real_system(initial)
        systems.append(product)
        return product

    def prepare_user(initial: RoleInput) -> PreparedContext:
        role_inputs.append(initial)
        product = real_prepare(initial)
        contexts.append(product)
        return product

    monkeypatch.setattr(windowing, "Pipe", FakeWindow)
    monkeypatch.setattr(preparing_user, "Pipe", FakePreparation)
    monkeypatch.setattr(references, "run", capture)
    monkeypatch.setattr(validating, "run", validate)
    monkeypatch.setattr(system, "run", render)
    monkeypatch.setattr(preparing_user, "run", prepare_user)
    state = local_state(case)
    if empty_history:
        # Synthetic valid D empty input, not a claim of Source fixture equivalence.
        for item in state.history.inputs:
            item.records.clear()
    state.history.validate()
    before = deepcopy(state)
    locks = LockRegistry()
    lock = locks.session(state.session_id)
    trace: list[str] = []
    expected: list[Stage] = (
        ["system", "references", "history", "global"]
        if observed_owner(case) is None
        else [
            "system",
            "history",
            "references",
            "history",
            "owner",
            "copy-history",
            "retain-events",
            "local",
        ]
    )
    async with lock:
        prepared = await preparing.run(
            PrepareInput(state, checking.run(submission(baseline(physical_case(case))))),
            input_filter=PassThrough(locks, trace),
            observer=Observer(locks, trace),
            new_operation_id=lambda: "synthetic-s9-rehearsal",
        )
        draft = drafting.run(DraftInput(prepared, None))
        draft_before = deepcopy(draft)
        if failure is not None:
            with pytest.raises(LeafError, match=failure):
                probing.run(draft)
            last = max(index for index, stage in enumerate(expected) if stage == failure)
            assert calls == expected[: last + 1] and not contexts
        else:
            result = probing.run(draft)
            context, local = result.context, result.system.captured.local
            assert result.system is systems[0] and context is contexts[0]
            initial = role_inputs[0]
            assert (
                initial.characters is draft.state.characters and initial.scene is draft.state.scene
            )
            assert initial.history is draft.state.history
            assert initial.local is local and initial.physical is result.system.captured.physical
            assert initial.story_summary is draft.state.story_summary
            assert (
                initial.direction_lines is result.system.captured.planning.planning.direction_lines
            )
            assert initial.extra_context is result.system.captured.planning.planning.director_lines
            assert context.references is refs[-1] and context.references is not refs[-2]
            assert validations[-1].references is context.references
            assert all(item.history is draft.state.history for item in validations)
            assert context.extra_context is initial.extra_context
            assert result.system.system.startswith("You are the Director")
            assert len(refs) == (4 if observed_owner(case) is None else 5)
            if local is None:
                assert isinstance(context.history, GlobalHistory)
                assert context.history.inputs is draft.state.history
                assert context.event_lines == () and not windows
                assert context.story_summary is initial.story_summary
                assert context.direction_lines is initial.direction_lines
            else:
                assert isinstance(context.history, LocalHistory)
                assert len(windows) == 1 and windows[0].container.input is local
                assert context.history.rows is windows[0].container.history
                assert len(context.history.rows) == len(local.history)
                assert all(
                    row is local.history[index] for index, row in enumerate(context.history.rows)
                )
                assert context.event_lines is local.event_lines
                assert context.story_summary is local.public_story_summary
                assert context.direction_lines is local.planning_lines
                if empty_history:
                    assert context.history.rows == [] and local.history == ()
            assert calls == expected
        assert state == before and draft == draft_before and lock.locked()
        assert trace == ["submitted", "filter", "effective"]
    assert not lock.locked()


@pytest.mark.parametrize("kind", ("history", "window", "role", "upper"))
def test_incomplete_terminals_reject(kind: Literal["history", "window", "role", "upper"]) -> None:
    with pytest.raises(RuntimeError):
        if kind == "history":
            HistoryPipe().materialize()
        elif kind == "window":
            WindowPipe().materialize()
        elif kind == "role":
            PreparationPipe().materialize()
        else:
            ProbePipe().materialize()

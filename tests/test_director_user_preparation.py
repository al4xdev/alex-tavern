"""Real captured inputs; malformed variants are boundary diagnostics, not Source reachability."""

from copy import deepcopy
from dataclasses import replace
from typing import Literal

import pytest
from local_capture_fakes import LocalCase, local_state, physical_case
from physical_capture_fakes import baseline
from probe_planning_fakes import Observer, PassThrough, submission

from backend_logic.roles.director.local.window.unbounded import run as windowing
from backend_logic.roles.director.local.window.unbounded.pipeline import Pipe as WindowPipe
from backend_logic.roles.director.prompts.user.prepare import run as preparing_user
from backend_logic.roles.director.prompts.user.prepare.contracts import (
    GlobalHistory,
    Input,
    LocalHistory,
)
from backend_logic.roles.director.prompts.user.prepare.pipeline import Pipe
from backend_logic.sessions.compaction.automatic.probe.system import run as system
from backend_logic.sessions.state.contracts import ControlOwnership
from backend_logic.sessions.turn.draft import run as drafting
from backend_logic.sessions.turn.draft.contracts import Input as DraftInput
from backend_logic.sessions.turn.input.check import run as checking
from backend_logic.sessions.turn.prepare import run as preparing
from backend_logic.sessions.turn.prepare.contracts import Input as PrepareInput
from backend_logic.storage.locks import LockRegistry
from backend_logic.world.characters.contracts import ActorId


async def captured_input(
    case: LocalCase, *, switch_control: bool = False, empty_history: bool = False
) -> Input:
    """Finish the actual locked prefix before testing private role boundaries."""
    state = local_state(case)
    if switch_control:
        state.control = ControlOwnership(ActorId("C2"))
    if empty_history:
        for item in state.history.inputs:
            item.records.clear()
    state.history.validate()
    locks = LockRegistry()
    trace: list[str] = []
    async with locks.session(state.session_id):
        prepared = await preparing.run(
            PrepareInput(state, checking.run(submission(baseline(physical_case(case))))),
            input_filter=PassThrough(locks, trace),
            observer=Observer(locks, trace),
            new_operation_id=lambda: "synthetic-s9-leaves",
        )
        draft = drafting.run(DraftInput(prepared, None))
        captured = system.run(draft).captured
        return Input(
            draft.state.characters,
            draft.state.scene,
            draft.state.history,
            captured.physical,
            captured.local,
            draft.state.story_summary,
            captured.planning.planning.direction_lines,
            captured.planning.planning.director_lines,
        )


async def test_global_aliases_none_direction_and_owner_guard() -> None:
    initial = await captured_input("no-front")
    before = deepcopy(initial)
    result = preparing_user.run(initial)
    assert isinstance(result.history, GlobalHistory)
    assert result.history.inputs is initial.history
    assert result.direction_lines is None and result.event_lines == ()
    assert result.extra_context is initial.extra_context
    assert initial == before
    physical = initial.physical
    assert physical is not None
    with pytest.raises(ValueError, match="Local physical owner"):
        preparing_user.run(replace(initial, physical=replace(physical, owner_front_id="frontA")))
    # Only owner ID is checked on this branch, not full physical registry admission.
    unscoped = replace(physical, owner_front_reference="not an owner ID")
    assert isinstance(
        preparing_user.run(replace(initial, physical=unscoped)).history, GlobalHistory
    )
    direction = ("global direction",)
    directed = preparing_user.run(replace(initial, direction_lines=direction, physical=None))
    assert directed.direction_lines is direction


@pytest.mark.parametrize("mismatch", ("missing", "game", "front", "id", "reference"))
async def test_owner_checks_all_four_components(
    mismatch: Literal["missing", "game", "front", "id", "reference"],
) -> None:
    initial = await captured_input("populated-control")
    physical = initial.physical
    assert physical is not None
    if mismatch == "missing":
        candidate = None
    elif mismatch == "game":
        candidate = replace(physical, game_revision=physical.game_revision + 1)
    elif mismatch == "front":
        candidate = replace(physical, front_revision=physical.front_revision + 1)
    elif mismatch == "id":
        candidate = replace(physical, owner_front_id="frontB")
    else:
        candidate = replace(physical, owner_front_reference="different reference")
    pipe = Pipe.get(replace(initial, physical=candidate)).capture_references().validate_history()
    before = deepcopy(pipe.container.input)
    with pytest.raises(ValueError, match="captured physical owner"):
        pipe.validate_owner()
    assert not pipe.container.owner_checked and pipe.container.window is None
    assert pipe.container.input == before


async def test_local_window_shallow_copy_and_local_rebindings() -> None:
    initial = await captured_input("mixed-focused-B")
    local = initial.local
    assert local is not None
    before = deepcopy(initial)
    pipe = Pipe.get(replace(initial, story_summary="wrong global", direction_lines=("wrong",)))
    pipe.capture_references().validate_history().validate_owner().capture_window().prepare_local()
    result, window = pipe.materialize(), pipe.container.window
    assert window is not None and isinstance(result.history, LocalHistory)
    assert result.history.rows is window.history
    assert all(a is b for a, b in zip(window.history, local.history, strict=True))
    assert result.event_lines is local.event_lines
    assert len(result.event_lines) == 5 and local.selected_event_indexes == frozenset((0, 2))
    assert result.direction_lines is local.planning_lines
    assert result.story_summary == "Synthetic public summary"
    assert initial == before
    another = windowing.run(local)
    assert another.history is not window.history
    another.history.clear()
    assert len(window.history) == len(local.history) == 8
    # Frozen captured rows do not freeze the nested undo image. The window must
    # retain it, not silently introduce an extra deepcopy or immutability claim.
    window.history[0].before.scene.location = "mutated captured before-image"
    assert local.history[0].before.scene.location == "mutated captured before-image"
    assert initial.history.inputs[1].before.scene.location != "mutated captured before-image"


async def test_empty_local_is_not_global() -> None:
    initial = await captured_input("populated-control")
    assert initial.local is not None
    local = replace(initial.local, history=(), event_lines=(), planning_lines=())
    result = preparing_user.run(replace(initial, local=local))
    assert isinstance(result.history, LocalHistory) and result.history.rows == []
    assert (
        result.event_lines is local.event_lines and result.direction_lines is local.planning_lines
    )


async def test_required_stages_and_wrong_branches() -> None:
    global_input = await captured_input("no-front")
    initial = await captured_input("populated-control")
    for pipe in (Pipe(), Pipe.get(initial), Pipe.get(initial).capture_references()):
        with pytest.raises(RuntimeError):
            pipe.validate_owner()
        with pytest.raises(RuntimeError):
            pipe.prepare_local()
        with pytest.raises(RuntimeError):
            pipe.prepare_global()
    for pipe in (Pipe.get(global_input), Pipe.get(global_input).capture_references()):
        with pytest.raises(RuntimeError):
            pipe.prepare_global()
    global_pipe = Pipe.get(global_input).capture_references().validate_history()
    with pytest.raises(RuntimeError):
        global_pipe.validate_owner()
    with pytest.raises(RuntimeError):
        global_pipe.prepare_local()
    local_pipe = Pipe.get(initial).capture_references().validate_history()
    with pytest.raises(RuntimeError):
        local_pipe.prepare_global()
    with pytest.raises(RuntimeError):
        local_pipe.prepare_local()
    local_pipe.validate_owner()
    with pytest.raises(RuntimeError):
        local_pipe.prepare_local()
    local_pipe.capture_window()
    local_pipe.container.history_checked = False
    with pytest.raises(RuntimeError):
        local_pipe.prepare_local()
    local_pipe.container.history_checked = True
    local_pipe.container.references = None
    with pytest.raises(RuntimeError):
        local_pipe.prepare_local()
    with pytest.raises(RuntimeError):
        local_pipe.validate_owner()
    global_pipe.container.references = None
    with pytest.raises(RuntimeError):
        global_pipe.prepare_global()
    pipe_window = WindowPipe()
    with pytest.raises(RuntimeError):
        pipe_window.copy_history()
    with pytest.raises(RuntimeError):
        pipe_window.retain_events()
    assert initial.local is not None
    with pytest.raises(RuntimeError):
        WindowPipe.get(initial.local).retain_events()


@pytest.mark.parametrize("bad_audience", (False, True))
async def test_global_excluded_records_validated_before_window(
    bad_audience: bool,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    initial = await captured_input("mixed-focused-B")
    # Already captured: mutate only this diagnostic global input after the real
    # prefix. The otherwise excluded historical-absence row must still fail.
    record = initial.history.inputs[0].records[0]
    if bad_audience:
        record.audience = [ActorId("unknown")]
    else:
        record.speaker = ActorId("unknown")
    calls: list[str] = []
    real_window = windowing.run

    # A typed Pipe override observes entry without replacing the real window algorithm.
    class ObservedWindow(WindowPipe):
        def copy_history(self) -> ObservedWindow:
            calls.append("window")
            super().copy_history()
            return self

    monkeypatch.setattr(windowing, "Pipe", ObservedWindow)
    with pytest.raises(ValueError):
        preparing_user.run(initial)
    assert calls == []
    assert real_window is windowing.run


async def test_stable_authors_no_control_field() -> None:
    initial = await captured_input("mixed-focused-B")
    result = preparing_user.run(initial)
    assert isinstance(result.history, LocalHistory)
    assert result.history.rows[6].record.speaker == ActorId("C1")
    assert result.history.rows[7].record.speaker == ActorId("C1")
    switched = preparing_user.run(await captured_input("mixed-focused-B", switch_control=True))
    assert isinstance(switched.history, LocalHistory)
    assert switched.history.rows[6].record.speaker == ActorId("C1")
    assert switched.history.rows[7].record.speaker == ActorId("C2")


async def test_actual_skip_prefix_empty_local_history() -> None:
    # Valid D input, not one of the Source ten cases: no provisional skip row.
    initial = await captured_input("skip-first", empty_history=True)
    assert initial.local is not None and initial.local.history == ()
    result = preparing_user.run(initial)
    assert isinstance(result.history, LocalHistory) and result.history.rows == []
    assert result.event_lines is initial.local.event_lines


async def test_global_branch_retains_all_record_kinds() -> None:
    initial = await captured_input("mixed-focused-B")
    # Isolate the global binding against already captured typed history. This
    # diagnostic combination is not claimed as a Send producer.
    result = preparing_user.run(replace(initial, local=None, physical=None))
    assert isinstance(result.history, GlobalHistory)
    assert result.history.inputs is initial.history
    assert any(
        record.speaker == "Narrator" and record.content_type == "narration"
        for item in result.history.inputs.inputs
        for record in item.records
    )
    assert sum(len(item.records) for item in result.history.inputs.inputs) == 15

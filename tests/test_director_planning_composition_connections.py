"""Real planning/child runs with declared typed fakes, not rendered-text parity."""

from copy import deepcopy
from typing import Literal

import pytest
from test_director_capture_source_s5_observations import observed_context, source_input_slice

from backend_logic.roles.director.planning import run as planning
from backend_logic.roles.director.planning.contracts import Input
from backend_logic.roles.director.planning.decisions.capture import run as capturing
from backend_logic.roles.director.planning.decisions.capture.contracts import DecisionContext
from backend_logic.roles.director.planning.decisions.capture.contracts import Input as CaptureInput
from backend_logic.roles.director.planning.decisions.describe import run as decisions
from backend_logic.roles.director.planning.decisions.describe.contracts import (
    DecisionEnvelope,
    PublicDecision,
)
from backend_logic.roles.director.planning.decisions.describe.pipeline import Pipe as DecisionPipe
from backend_logic.roles.director.planning.direction.describe import run as direction
from backend_logic.roles.director.planning.direction.describe.contracts import (
    Input as DirectionInput,
)
from backend_logic.roles.director.planning.direction.describe.pipeline import Pipe as DirectionPipe
from backend_logic.world.characters.contracts import ActorId
from backend_logic.world.direction.contracts import Act, Direction

type Mode = Literal["none", "front", "global"]
type Failure = Literal["none", "capture", "direction", "decisions"]


@pytest.mark.parametrize("mode", ("none", "front", "global"))
@pytest.mark.parametrize("failure", ("none", "capture", "direction", "decisions"))
def test_real_planning_handoffs_order_optional_direction_and_failures(
    monkeypatch: pytest.MonkeyPatch, mode: Mode, failure: Failure
) -> None:
    initial = Input(
        source_input_slice("populated-control" if mode == "front" else "no-front"),
        Direction("Synthetic premise", [Act("act1", "Summary", "Exit", 4, "Event")], 0, 0)
        if mode == "global"
        else None,
        ("Extra one", "Extra two"),
    )
    before = deepcopy(initial)
    calls: list[str] = []
    captured: list[DecisionContext] = []
    real_capture = capturing.run
    direction_return = ("Direction fixture line",)
    decision_return = ("Decision fixture heading", "Decision fixture payload")

    def capture(candidate: CaptureInput) -> DecisionContext:
        assert candidate is initial.capture
        calls.append("capture")
        if failure == "capture":
            raise ValueError("synthetic capture failure")
        result = real_capture(candidate)
        captured.append(result)
        return result

    def describe(candidate: DirectionInput) -> tuple[str, ...]:
        assert candidate.direction is initial.direction
        assert candidate.characters is initial.capture.characters
        assert candidate.front_state is initial.capture.front_state
        assert candidate.front_id == initial.capture.front_id
        calls.append("direction")
        if failure == "direction":
            raise ValueError("synthetic direction failure")
        return direction_return

    def project(candidate: DecisionContext) -> tuple[str, str]:
        assert candidate is captured[0]
        calls.append("decisions")
        if failure == "decisions":
            raise ValueError("synthetic decisions failure")
        return decision_return

    monkeypatch.setattr(capturing, "run", capture)
    monkeypatch.setattr(direction, "run", describe)
    monkeypatch.setattr(decisions, "run", project)
    expected_order = ["capture"]
    if mode != "none":
        expected_order.append("direction")
    expected_order.append("decisions")
    fails = failure != "none" and not (failure == "direction" and mode == "none")
    if fails:
        with pytest.raises(ValueError, match=f"synthetic {failure} failure"):
            planning.run(initial)
        expected_order = expected_order[: expected_order.index(failure) + 1]
    else:
        result = planning.run(initial)
        assert result.decision_context is captured[0]
        assert result.director_lines == initial.extra_context + decision_return
        if mode == "none":
            assert result.direction_lines is None
        else:
            assert result.direction_lines is direction_return
    assert calls == expected_order
    assert initial == before


@pytest.mark.parametrize("reject_render", (False, True))
def test_real_decision_run_stage_data_and_render_failure(
    monkeypatch: pytest.MonkeyPatch, reject_render: bool
) -> None:
    initial = observed_context("populated-control")
    before = deepcopy(initial)
    calls: list[str] = []
    instances: list[DecisionPipe] = []
    rendered = ("Fixture heading", "Fixture JSON")

    def index(pipe: DecisionPipe) -> DecisionPipe:
        assert pipe.container.input is initial
        instances.append(pipe)
        calls.append("index")
        pipe.container.names = dict(initial.actors)
        pipe.container.events = dict(initial.event_references)
        pipe.container.indexed = True
        return pipe

    def project(pipe: DecisionPipe) -> DecisionPipe:
        assert pipe is instances[0]
        assert pipe.container.indexed
        calls.append("project")
        pipe.container.pending = [
            PublicDecision(
                actor_ref=pipe.container.names[ActorId("C1")],
                front=initial.owner_front_reference,
                question=initial.pending[0].question,
                depends_on_events=[pipe.container.events["eventA"]],
            )
        ]
        pipe.container.envelope = DecisionEnvelope(
            front=initial.owner_front_reference, decisions=pipe.container.pending
        )
        pipe.container.projected = True
        return pipe

    def render(pipe: DecisionPipe) -> DecisionPipe:
        assert pipe is instances[0]
        assert pipe.container.projected
        assert pipe.container.envelope is not None
        assert pipe.container.envelope["decisions"][0]["actor_ref"] == "Synthetic Ada"
        calls.append("render")
        if reject_render:
            raise ValueError("synthetic render failure")
        pipe.container.lines = rendered
        return pipe

    monkeypatch.setattr(DecisionPipe, "index_references", index)
    monkeypatch.setattr(DecisionPipe, "project_pending", project)
    monkeypatch.setattr(DecisionPipe, "render", render)
    if reject_render:
        with pytest.raises(ValueError, match="synthetic render failure"):
            decisions.run(initial)
        with pytest.raises(RuntimeError, match="have not completed"):
            instances[0].materialize()
    else:
        assert decisions.run(initial) is rendered
    assert calls == ["index", "project", "render"]
    assert initial == before


@pytest.mark.parametrize("reject_beat", (False, True))
def test_real_direction_run_stage_data_and_beat_failure(
    monkeypatch: pytest.MonkeyPatch, reject_beat: bool
) -> None:
    source = source_input_slice("populated-control")
    initial = DirectionInput(None, source.front_state, source.characters, source.front_id)
    before = deepcopy(initial)
    calls: list[str] = []
    instances: list[DirectionPipe] = []

    def global_lines(pipe: DirectionPipe) -> DirectionPipe:
        assert pipe.container.input is initial
        instances.append(pipe)
        calls.append("global")
        pipe.container.lines = ["Fixture global heading"]
        pipe.container.global_described = True
        return pipe

    def front(pipe: DirectionPipe) -> DirectionPipe:
        assert pipe is instances[0]
        assert pipe.container.global_described
        calls.append("front")
        pipe.container.selected = initial.front_state.fronts[1]
        assert pipe.container.selected.front_id == initial.front_id
        pipe.container.lines.append(pipe.container.selected.label)
        pipe.container.front_described = True
        return pipe

    def beat(pipe: DirectionPipe) -> DirectionPipe:
        assert pipe is instances[0]
        assert pipe.container.front_described
        assert pipe.container.selected is not None
        calls.append("beat")
        if reject_beat:
            raise ValueError("synthetic beat failure")
        pipe.container.beat = pipe.container.selected.beats[0]
        pipe.container.lines.append(pipe.container.beat.objective)
        pipe.container.beat_described = True
        return pipe

    monkeypatch.setattr(DirectionPipe, "describe_global", global_lines)
    monkeypatch.setattr(DirectionPipe, "describe_front", front)
    monkeypatch.setattr(DirectionPipe, "describe_beat", beat)
    if reject_beat:
        with pytest.raises(ValueError, match="synthetic beat failure"):
            direction.run(initial)
        with pytest.raises(RuntimeError, match="have not completed"):
            instances[0].materialize()
    else:
        result = direction.run(initial)
        instances[0].container.lines.clear()
        assert result == ("Fixture global heading", "Synthetic alcove", "Consider the letter")
    assert calls == ["global", "front", "beat"]
    assert initial == before

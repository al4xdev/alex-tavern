"""Rehearse the real run with typed stage fakes, not graph-rule equivalence."""

from copy import deepcopy

import pytest

from backend_logic.world.characters.contracts import ActorId
from backend_logic.world.fronts.contracts import FrontState, NarrativeFront
from backend_logic.world.fronts.validate import run as validation
from backend_logic.world.fronts.validate.contracts import Input
from backend_logic.world.fronts.validate.pipeline import Pipe


@pytest.mark.parametrize("reject_dependencies", (False, True))
def test_real_run_stage_order_and_failure_barrier(
    monkeypatch: pytest.MonkeyPatch, reject_dependencies: bool
) -> None:
    actor = ActorId("C1")
    state = FrontState(
        2,
        [
            NarrativeFront(
                "frontA",
                "Alcove",
                "A letter waits",
                [actor],
                "active",
                ["entity-one.integrity"],
                [],
            )
        ],
        [],
        [],
        None,
    )
    initial = Input(state, frozenset({actor}), frozenset({"entity-one.integrity"}))
    before = deepcopy(initial)
    order: list[str] = []
    instances: list[Pipe] = []

    def record(pipe: Pipe, name: str, index: int) -> None:
        assert pipe.container.input is initial
        assert pipe.container.input.state is state
        assert len(order) == index
        if not instances:
            instances.append(pipe)
        assert instances[0] is pipe
        order.append(name)

    def shape(pipe: Pipe) -> Pipe:
        record(pipe, "shape", 0)
        assert not pipe.container.shape_checked
        pipe.container.shape_checked = True
        return pipe

    def counters(pipe: Pipe) -> Pipe:
        record(pipe, "counters", 1)
        assert pipe.container.shape_checked
        pipe.container.counters_checked = True
        return pipe

    def identities(pipe: Pipe) -> Pipe:
        record(pipe, "identities", 2)
        assert pipe.container.counters_checked
        pipe.container.identities_checked = True
        return pipe

    def dependencies(pipe: Pipe) -> Pipe:
        record(pipe, "dependencies", 3)
        assert pipe.container.identities_checked
        if reject_dependencies:
            raise ValueError("synthetic dependency failure")
        pipe.container.dependencies_checked = True
        return pipe

    def decisions(pipe: Pipe) -> Pipe:
        record(pipe, "decisions", 4)
        assert pipe.container.dependencies_checked
        pipe.container.decisions_checked = True
        return pipe

    def events(pipe: Pipe) -> Pipe:
        record(pipe, "events", 5)
        assert pipe.container.decisions_checked
        pipe.container.events_checked = True
        return pipe

    def fronts(pipe: Pipe) -> Pipe:
        record(pipe, "fronts", 6)
        assert pipe.container.events_checked
        pipe.container.fronts_checked = True
        return pipe

    def successors(pipe: Pipe) -> Pipe:
        record(pipe, "successors", 7)
        assert pipe.container.fronts_checked
        pipe.container.successors_checked = True
        return pipe

    monkeypatch.setattr(Pipe, "validate_shape", shape)
    monkeypatch.setattr(Pipe, "validate_counters", counters)
    monkeypatch.setattr(Pipe, "validate_identities", identities)
    monkeypatch.setattr(Pipe, "validate_dependencies", dependencies)
    monkeypatch.setattr(Pipe, "validate_decisions", decisions)
    monkeypatch.setattr(Pipe, "validate_events", events)
    monkeypatch.setattr(Pipe, "validate_fronts", fronts)
    monkeypatch.setattr(Pipe, "validate_successors", successors)
    if reject_dependencies:
        with pytest.raises(ValueError, match="synthetic dependency failure"):
            validation.run(initial)
        assert order == ["shape", "counters", "identities", "dependencies"]
        assert not instances[0].container.dependencies_checked
        with pytest.raises(RuntimeError, match="has not completed"):
            instances[0].materialize()
    else:
        validation.run(initial)
        assert order == [
            "shape",
            "counters",
            "identities",
            "dependencies",
            "decisions",
            "events",
            "fronts",
            "successors",
        ]
        instances[0].materialize()
    assert initial == before

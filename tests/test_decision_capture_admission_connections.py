"""Graph handoff rehearsal and real capture integration, not prompt parity."""

from copy import deepcopy

import pytest

from backend_logic.roles.director.planning.decisions.capture import run as capturing
from backend_logic.roles.director.planning.decisions.capture.contracts import Input
from backend_logic.roles.director.planning.decisions.capture.pipeline import Pipe
from backend_logic.world.characters.contracts import ActorId, Body, Character, Mind
from backend_logic.world.fronts.contracts import FrontState, NarrativeFront
from backend_logic.world.fronts.validate import run as validation
from backend_logic.world.fronts.validate.contracts import Input as GraphInput
from backend_logic.world.physical.contracts import DurableState, ObjectEntity, PhysicalValue
from backend_logic.world.scene.contracts import Scene


def fixture() -> Input:
    actor = ActorId("C1")
    return Input(
        7,
        {actor: Character(Mind("Ada", "careful", [], "calm"), Body("Body label", "coat", "blue"))},
        Scene("Room", "noon", [actor, "Player"], {}, {}, {}),
        FrontState(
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
        ),
        DurableState(
            physical_entities={
                "entity-one": ObjectEntity(
                    "entity-one",
                    "letter",
                    None,
                    1,
                    "update-one",
                    {"integrity": PhysicalValue("intact", 1, "update-one", None)},
                ),
            }
        ),
        "frontA",
    )


def test_real_capture_run_passes_exact_graph_and_derived_refs(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    initial = fixture()
    before = deepcopy(initial)
    received: list[GraphInput] = []

    def admit(candidate: GraphInput) -> None:
        assert candidate.state is initial.front_state
        assert candidate.character_ids == frozenset({ActorId("C1")})
        # Canonical entity identity, NOT the public physical key ("letter").
        assert candidate.fact_references == frozenset({"entity-one.integrity"})
        received.append(candidate)

    monkeypatch.setattr(validation, "run", admit)
    context = capturing.run(initial)
    assert context.game_revision == 7
    assert context.front_revision == 2
    assert context.owner_front_id == "frontA"
    assert context.owner_front_reference == "Alcove"
    assert context.actors == ((ActorId("C1"), "Ada"),)
    assert context.pending == ()
    assert context.event_references == ()
    assert len(received) == 1
    assert initial == before


def test_failed_graph_never_marks_capture_admitted(monkeypatch: pytest.MonkeyPatch) -> None:
    initial = fixture()
    before = deepcopy(initial)
    pipe = Pipe.get(initial)

    def reject(candidate: GraphInput) -> None:
        assert candidate.state is initial.front_state
        raise ValueError("synthetic graph rejection")

    monkeypatch.setattr(validation, "run", reject)
    with pytest.raises(ValueError, match="synthetic graph rejection"):
        pipe.validate_graph()
    assert not pipe.container.graph_checked
    assert pipe.container.context is None
    assert initial == before
    with pytest.raises(RuntimeError, match="has not completed"):
        pipe.materialize()


def test_real_admission_completes_capture_without_mutation() -> None:
    initial = fixture()
    before = deepcopy(initial)
    pipe = Pipe.get(initial).validate_graph()
    assert pipe.container.graph_checked
    assert pipe.container.context is None
    context = capturing.run(initial)
    assert context.game_revision == 7
    assert context.front_revision == 2
    assert context.owner_front_id == "frontA"
    assert context.owner_front_reference == "Alcove"
    assert context.actors == ((ActorId("C1"), "Ada"),)
    assert context.pending == ()
    assert context.event_references == ()
    assert initial == before


def test_real_graph_rejects_unknown_fact_before_reference_capture() -> None:
    initial = fixture()
    initial.front_state.fronts[0].fact_references.append("unknown.integrity")
    before = deepcopy(initial)
    pipe = Pipe.get(initial)
    with pytest.raises(ValueError, match="Unknown canonical fact"):
        pipe.validate_graph()
    assert not pipe.container.graph_checked
    assert pipe.container.context is None
    assert initial == before
    with pytest.raises(ValueError, match="Unknown canonical fact"):
        capturing.run(initial)
    assert initial == before

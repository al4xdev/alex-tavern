"""Synthetic D records against statically read Source guards, not differential execution."""

from copy import deepcopy
from dataclasses import replace

import pytest

from backend_logic.roles.director.planning.decisions.capture import run as capturing
from backend_logic.roles.director.planning.decisions.capture.contracts import Input as CaptureInput
from backend_logic.roles.director.planning.decisions.capture.pipeline import Pipe as CapturePipe
from backend_logic.world.characters.contracts import ActorId, Body, Character, Mind
from backend_logic.world.fronts.contracts import (
    FrontBeat,
    FrontEvent,
    FrontState,
    NarrativeFront,
    PendingDecision,
)
from backend_logic.world.fronts.validate import run as validating
from backend_logic.world.fronts.validate.contracts import Input
from backend_logic.world.fronts.validate.pipeline import Pipe
from backend_logic.world.physical.contracts import DurableState, ObjectEntity, PhysicalValue
from backend_logic.world.physical.receipts import PhysicalCondition, PhysicalReceipt
from backend_logic.world.scene.contracts import Scene


def fixture() -> Input:
    c1, c2 = ActorId("C1"), ActorId("C2")
    fronts = [
        NarrativeFront(
            identity,
            label,
            "Waiting",
            [actor],
            "active",
            ["entity.integrity"],
            [
                FrontBeat(
                    "beat" + identity, "Observe", "Evidence", "active", [], 0, 6, [], [], "", []
                )
            ],
        )
        for identity, label, actor in (("B", "Balcony", c2), ("A", "Alcove", c1))
    ]
    events = [
        FrontEvent(
            identity, owner, [owner], "observation", [], "Observed", public, [actor], [owner], 1
        )
        for identity, owner, public, actor in (
            ("eA", "A", "publicA", c1),
            ("eB", "B", "publicB", c2),
            ("eEmpty", "A", "", c1),
        )
    ]
    decisions = [
        PendingDecision(identity, owner, actor, "What now?", [], "pending", None, "")
        for identity, owner, actor in (
            ("localA", "A", c1),
            ("localB", "B", c2),
            ("globalC1", None, c1),
            ("globalC2", None, c2),
        )
    ]
    return Input(
        FrontState(2, fronts, events, decisions, "B"),
        frozenset({c1, c2}),
        frozenset({"entity.integrity"}),
    )


def test_s5_shaped_graph_is_unchanged() -> None:
    initial = fixture()
    before = deepcopy(initial)
    validating.run(initial)
    assert initial == before
    assert [front.front_id for front in initial.state.fronts] == ["B", "A"]
    validating.run(Input(FrontState(0, [], [], [], None), frozenset(), frozenset()))


@pytest.mark.parametrize("defect", range(48))
def test_rejects_graph_constraints_without_mutation(defect: int) -> None:
    initial = fixture()
    state = initial.state
    front = state.fronts[0]
    beat = front.beats[0]
    event = state.events[0]
    decision = state.decisions[0]
    condition = PhysicalCondition("door", "aperture", "open", "attained")
    match defect:
        case 0:
            state.revision = -1
        case 1:
            event.turn_number = -1
        case 2:
            beat.budget_resolutions = 0
        case 3:
            beat.budget_resolutions = 21
        case 4:
            beat.resolutions_elapsed = -1
        case 5:
            front.front_id = "A"
        case 6:
            front.label = "Alcove"
        case 7:
            event.event_id = "eB"
        case 8:
            event.public_reference = "publicB"
        case 9:
            event.public_reference = " "
        case 10:
            decision.decision_id = "localB"
        case 11:
            decision.decision_id = "eA"
        case 12:
            decision.question = " "
        case 13:
            decision.depends_on = ["missing"]
        case 14:
            decision.depends_on = ["eA", "eA"]
        case 15:
            decision.depends_on = ["localB"]
            state.decisions[1].depends_on = ["localA"]
        case 16:
            state.scheduler_cursor = "missing"
        case 17:
            decision.actor_id = ActorId("missing")
        case 18:
            decision.front_id = "missing"
        case 19:
            decision.front_id = "B"
        case 20:
            decision.status = "answered"
        case 21:
            decision.status = "answered"
            decision.resolution_event_id = "eB"
        case 22:
            decision.status = "invalidated"
        case 23:
            event.affected_front_ids = ["A", "A"]
        case 24:
            event.delivered_front_ids = ["B"]
        case 25:
            event.witness_ids = [ActorId("missing")]
        case 26:
            event.affected_front_ids = ["A", "missing"]
        case 27:
            event.origin_front_id = "missing"
        case 28:
            front.participants.append(ActorId("C1"))
        case 29:
            front.fact_references = ["missing"]
        case 30:
            front.beats.append(replace(beat, beat_id="extra"))
        case 31:
            beat.status = "suspended"
        case 32:
            beat.physical_conditions = [condition, condition]
        case 33:
            beat.attained_conditions = [condition]
        case 34:
            beat.status = "abandoned"
        case 35:
            beat.status = "replaced"
            beat.disposition_reason = "New direction"
        case 36:
            beat.successor_ids = ["beatA"]
        case 37:
            beat.evidence_event_ids = ["eA"]
        case 38:
            beat.status = "completed"
        case 39:
            beat.beat_id = "beatA"
        case 40:
            beat.status = "abandoned"
            beat.disposition_reason = "Moved"
            beat.successor_ids = ["missing"]
        case 41:
            beat.status = "abandoned"
            beat.disposition_reason = "Moved"
            beat.successor_ids = ["beatB"]
        case 42:
            for item, target in zip(state.fronts, ("beatA", "beatB"), strict=True):
                item.beats[0].status = "replaced"
                item.beats[0].disposition_reason = "Moved"
                item.beats[0].successor_ids = [target]
        case 43:
            front.participants.append(ActorId("C2"))
        case 44:
            front.fact_references *= 2
        case 45:
            event.witness_ids *= 2
        case 46:
            event.delivered_front_ids *= 2
        case 47:
            beat.evidence_event_ids = ["missing"]
    before = deepcopy(initial)
    with pytest.raises(ValueError):
        validating.run(initial)
    assert initial == before


@pytest.mark.parametrize("defect", range(18))
def test_exact_runtime_shapes_and_boolean_counters(defect: int) -> None:
    initial = fixture()
    state = initial.state
    front = state.fronts[0]
    beat = front.beats[0]
    decision = state.decisions[0]
    # Test-only corruption represents an unvalidated extension, not a typed constructor.
    match defect:
        case 0:
            state.revision = True
        case 1:
            state.events[0].turn_number = False
        case 2:
            beat.budget_resolutions = True
        case 3:
            beat.resolutions_elapsed = False
        case 4:
            object.__setattr__(state, "fronts", tuple[NarrativeFront, ...](state.fronts))
        case 5:
            object.__setattr__(front, "beats", tuple[FrontBeat, ...](front.beats))
        case 6:
            object.__setattr__(front, "status", "gone")
        case 7:
            object.__setattr__(beat, "status", "gone")
        case 8:
            object.__setattr__(decision, "status", "gone")
        case 9:
            object.__setattr__(decision, "actor_id", 1)
        case 10:
            object.__setattr__(decision, "depends_on", list[int]((1,)))
        case 11:
            object.__setattr__(state, "scheduler_cursor", 1)
        case 12:
            object.__setattr__(beat, "physical_conditions", list[int]((1,)))
        case 13:
            object.__setattr__(front, "participants", list[int]((1,)))
        case 14:
            object.__setattr__(state, "decisions", list[NarrativeFront]((front,)))
        case 15:
            object.__setattr__(beat, "disposition_reason", None)
        case 16:
            object.__setattr__(front, "situation", None)
        case 17:
            object.__setattr__(state, "events", list[NarrativeFront]((front,)))
    before = deepcopy(initial)
    with pytest.raises(ValueError):
        validating.run(initial)
    assert initial == before


def test_receipts_reused_and_transition_identity_unique() -> None:
    initial = fixture()
    receipt = PhysicalReceipt(
        "transition", "door-id", "door", "passage", "aperture", "closed", "open", "u1", "t1", 1
    )
    for event in initial.state.events[:2]:
        event.event_kind = "physical_outcome"
        event.physical_changes = [receipt]
    before = deepcopy(initial)
    with pytest.raises(ValueError, match="Duplicate physical transition"):
        validating.run(initial)
    assert initial == before
    initial.state.events[1].physical_changes = [replace(receipt, transition_id="t2")]
    validating.run(initial)
    initial.state.events[0].physical_changes = [replace(receipt, to_state="dead")]
    with pytest.raises(ValueError, match="target state"):
        validating.run(initial)


def test_source_order_and_stage_barriers() -> None:
    initial = fixture()
    initial.state.revision = -1
    initial.state.events[0].turn_number = True
    with pytest.raises(ValueError, match="type for event.turn_number"):
        validating.run(initial)
    initial.state.events[0].turn_number = 1
    with pytest.raises(ValueError, match="Negative front revision"):
        validating.run(initial)
    initial.state.revision = 2
    initial.state.scheduler_cursor = "missing"
    initial.state.decisions[0].depends_on = ["localA"]
    with pytest.raises(ValueError, match="Cyclic decision"):
        validating.run(initial)
    for stage in (
        Pipe.validate_counters,
        Pipe.validate_identities,
        Pipe.validate_dependencies,
        Pipe.validate_decisions,
        Pipe.validate_events,
        Pipe.validate_fronts,
        Pipe.validate_successors,
    ):
        with pytest.raises(RuntimeError):
            stage(Pipe.get(fixture()))
    with pytest.raises(RuntimeError):
        Pipe().validate_shape()
    with pytest.raises(RuntimeError):
        Pipe.get(fixture()).materialize()


def test_graph_does_not_claim_canonical_physical_admission() -> None:
    initial = fixture()
    # Closed typed tokens, but invalid pairing and no canonical registration.
    condition = PhysicalCondition("unregistered", "aperture", "dead", "current")
    beat = initial.state.fronts[0].beats[0]
    beat.physical_conditions = [condition]
    beat.attained_conditions = [condition, condition]
    # Source graph allows repeated attainment/current mode here; physical owner does not.
    validating.run(initial)


def test_answered_global_local_and_closed_assignment_exemption() -> None:
    initial = fixture()
    state = initial.state
    state.decisions[0].status = "answered"
    state.decisions[0].resolution_event_id = "eA"
    state.decisions[2].status = "answered"
    state.decisions[2].resolution_event_id = "eEmpty"
    state.events[2].origin_front_id = None
    state.decisions[3].status = "invalidated"
    state.decisions[3].reason = "Superseded"
    state.fronts.append(NarrativeFront("old", "Old", "Done", [ActorId("C1")], "closed", [], []))
    validating.run(initial)


def test_real_capture_admission_then_scope_ambiguity() -> None:
    graph = fixture()
    characters = {
        actor: Character(Mind(name, "careful", [], "calm"), Body("body", "coat", "blue"))
        for actor, name in ((ActorId("C1"), "Ada"), (ActorId("C2"), "Ben"))
    }
    initial = CaptureInput(
        7,
        characters,
        Scene("Room", "noon", list(characters), {}, {}, {}),
        graph.state,
        DurableState(
            physical_entities={
                "entity": ObjectEntity(
                    "entity",
                    "letter",
                    None,
                    1,
                    "u1",
                    {"integrity": PhysicalValue("intact", 1, "u1", None)},
                )
            }
        ),
        "A",
    )
    before = deepcopy(initial)
    pipe = CapturePipe.get(initial).validate_graph()
    assert pipe.container.graph_checked
    assert initial == before
    # Graph-valid local/global questions coincide; capture must refuse the ambiguity.
    with pytest.raises(ValueError, match="Ambiguous or out-of-scope pending decision"):
        capturing.run(initial)
    assert initial == before
    initial.front_state.fronts[0].fact_references = ["letter.integrity"]
    before = deepcopy(initial)
    pipe = CapturePipe.get(initial)
    with pytest.raises(ValueError, match="Unknown canonical fact"):
        pipe.validate_graph()
    assert not pipe.container.graph_checked
    assert initial == before

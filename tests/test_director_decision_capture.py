"""S5-shaped capture values, not full Source execution or model-payload parity.

A/B expectations use observed segment05-result-02.json decision_context values
(lines130–175 and285–329). Rejection cases are static Source guard tests.
"""

from copy import deepcopy
from dataclasses import FrozenInstanceError, replace

import pytest

from backend_logic.roles.director.planning.decisions.capture import run as capturing
from backend_logic.roles.director.planning.decisions.capture.contracts import (
    CapturedDecision,
    DecisionContext,
    Input,
)
from backend_logic.roles.director.planning.decisions.capture.pipeline import Pipe
from backend_logic.world.characters.contracts import ActorId, Body, Character, Mind
from backend_logic.world.fronts.contracts import (
    FrontEvent,
    FrontState,
    FrontStatus,
    NarrativeFront,
    PendingDecision,
)
from backend_logic.world.physical.contracts import DurableState, ObjectEntity, PhysicalValue
from backend_logic.world.scene.contracts import Scene


def fixture(front_id: str | None = "frontA") -> Input:
    c1, c2 = ActorId("C1"), ActorId("C2")
    return Input(
        0,
        {
            c1: Character(Mind("Synthetic Ada", "", [], ""), Body("Synthetic Ada body", "", "")),
            c2: Character(Mind("Synthetic Bo", "", [], ""), Body("Synthetic Bo body", "", "")),
        },
        Scene("Room", "noon", [c2, c1, "Player"], {}, {}, {}),
        FrontState(
            0,
            [
                NarrativeFront("frontB", "Synthetic balcony", "", [c2], "active", [], []),
                NarrativeFront(
                    "frontA", "Synthetic alcove", "", [c1], "active", ["entity.integrity"], []
                ),
            ],
            [
                FrontEvent(
                    identity,
                    owner,
                    [owner],
                    "observation",
                    [],
                    "Observed",
                    public,
                    [actor],
                    [owner],
                    0,
                )
                for identity, owner, public, actor in (
                    ("eventA", "frontA", "The noticed letter", c1),
                    ("eventB", "frontB", "The noticed bell", c2),
                    ("eventSilent", "frontA", "", c1),
                )
            ],
            [
                PendingDecision(
                    "localA", "frontA", c1, "Open the letter?", ["eventA"], "pending", None, ""
                ),
                PendingDecision(
                    "localB", "frontB", c2, "Ring the bell?", ["eventB"], "pending", None, ""
                ),
                PendingDecision(
                    "globalC1",
                    None,
                    c1,
                    "Keep the letter?",
                    ["eventA", "eventSilent"],
                    "pending",
                    None,
                    "",
                ),
                PendingDecision(
                    "globalC2", None, c2, "Leave the balcony?", ["eventB"], "pending", None, ""
                ),
            ],
            "frontB",
        ),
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
        front_id,
    )


@pytest.mark.parametrize("front_id", ("frontA", "frontB"))
def test_s5_observed_context_values_and_detachment(front_id: str) -> None:
    initial = fixture(front_id)
    before = deepcopy(initial)
    context = capturing.run(initial)
    if front_id == "frontA":
        expected = DecisionContext(
            0,
            0,
            "frontA",
            "Synthetic alcove",
            ((ActorId("C1"), "Synthetic Ada"),),
            (
                CapturedDecision(
                    "localA", "frontA", ActorId("C1"), "Open the letter?", ("eventA",)
                ),
                CapturedDecision(
                    "globalC1", None, ActorId("C1"), "Keep the letter?", ("eventA", "eventSilent")
                ),
            ),
            (("eventA", "The noticed letter"), ("eventB", "The noticed bell"), ("eventSilent", "")),
        )
    else:
        expected = DecisionContext(
            0,
            0,
            "frontB",
            "Synthetic balcony",
            ((ActorId("C2"), "Synthetic Bo"),),
            (
                CapturedDecision("localB", "frontB", ActorId("C2"), "Ring the bell?", ("eventB",)),
                CapturedDecision(
                    "globalC2", None, ActorId("C2"), "Leave the balcony?", ("eventB",)
                ),
            ),
            (("eventA", "The noticed letter"), ("eventB", "The noticed bell"), ("eventSilent", "")),
        )
    assert context == expected
    assert initial == before
    for front in initial.front_state.fronts:
        front.label = "changed"
        front.participants.clear()
    for decision in initial.front_state.decisions:
        decision.question = "changed"
        decision.depends_on.clear()
    for event in initial.front_state.events:
        event.public_reference = "changed"
    for character in initial.characters.values():
        character.mind.name = "changed"
    initial.front_state.revision = 99
    initial.front_state.events.clear()
    initial.front_state.decisions.clear()
    initial.scene.present_characters.clear()
    assert context == expected
    with pytest.raises(FrozenInstanceError):
        context.__setattr__("front_revision", 99)
    with pytest.raises(FrozenInstanceError):
        context.pending[0].__setattr__("depends_on", ())


def test_no_front_with_and_without_global_decisions() -> None:
    initial = fixture(None)
    context = capturing.run(initial)
    assert context.owner_front_id is context.owner_front_reference is None
    assert context.actors == ((ActorId("C1"), "Synthetic Ada"), (ActorId("C2"), "Synthetic Bo"))
    assert tuple(item.decision_id for item in context.pending) == ("globalC1", "globalC2")
    assert len(context.event_references) == 3
    # The observed S5 no-front receipt had no fronts, events or decisions.
    initial.front_state.fronts.clear()
    initial.front_state.events.clear()
    initial.front_state.decisions.clear()
    initial.front_state.scheduler_cursor = None
    assert capturing.run(initial) == DecisionContext(0, 0, None, None, context.actors, (), ())


def test_present_cast_order_and_pending_original_order() -> None:
    initial = fixture("frontA")
    initial.front_state.fronts[0].status = "closed"
    initial.front_state.decisions[1].status = "invalidated"
    initial.front_state.decisions[1].reason = "Owner closed"
    initial.front_state.fronts[1].participants = [ActorId("C2"), ActorId("C1")]
    initial.front_state.decisions.reverse()
    initial = replace(initial, game_revision=7)
    initial.front_state.revision = 2
    context = capturing.run(initial)
    assert (context.game_revision, context.front_revision) == (7, 2)
    assert context.actors == ((ActorId("C1"), "Synthetic Ada"), (ActorId("C2"), "Synthetic Bo"))
    assert tuple(item.decision_id for item in context.pending) == ("globalC2", "globalC1", "localA")


@pytest.mark.parametrize("front_id", ("frontA", "missing", None))
def test_absent_global_recipient_rejected_before_owner_resolution(front_id: str | None) -> None:
    initial = fixture(front_id)
    initial.scene.present_characters = [ActorId("C1"), "Player"]
    before = deepcopy(initial)
    pipe = Pipe.get(initial).validate_graph().capture_references()
    with pytest.raises(ValueError, match="Global decision recipient left"):
        pipe.capture_scope()
    assert pipe.container.graph_checked
    assert pipe.container.references is not None
    assert pipe.container.owner is None
    assert pipe.container.context is None
    assert initial == before
    with pytest.raises(RuntimeError):
        pipe.materialize()


@pytest.mark.parametrize("status", ("active", "suspended", "closed"))
def test_owner_status_and_unknown_owner(status: FrontStatus) -> None:
    initial = fixture()
    initial.front_state.fronts[1].status = status
    if status == "closed":
        # Reach scope refusal through a valid graph, not an orphan pending decision.
        initial.front_state.decisions[0].status = "invalidated"
        initial.front_state.decisions[0].reason = "Owner closed"
    if status == "active":
        assert capturing.run(initial).owner_front_id == "frontA"
    else:
        with pytest.raises(ValueError, match="active captured owner"):
            capturing.run(initial)
    with pytest.raises(ValueError, match="active captured owner"):
        capturing.run(replace(initial, front_id="missing"))


def test_ambiguity_local_absence_and_nonpending_filter() -> None:
    initial = fixture()
    initial.front_state.decisions[2].question = "Open the letter?"
    pipe = Pipe.get(initial).validate_graph().capture_references()
    with pytest.raises(ValueError, match="Ambiguous or out-of-scope"):
        pipe.capture_scope()
    assert pipe.container.context is None
    initial = fixture()
    initial.scene.present_characters = [ActorId("C2"), "Player"]
    initial.front_state.decisions[2].status = "invalidated"
    initial.front_state.decisions[2].reason = "Recipient left"
    with pytest.raises(ValueError, match="Ambiguous or out-of-scope"):
        capturing.run(initial)
    initial.front_state.decisions[0].status = "answered"
    initial.front_state.decisions[0].resolution_event_id = "eventA"
    context = capturing.run(initial)
    assert context.actors == ()
    assert context.pending == ()
    assert len(context.event_references) == 3


def test_question_dependencies_remain_private_ids_not_rendered() -> None:
    initial = fixture()
    initial.front_state.decisions[0].depends_on = ["globalC1"]
    initial.front_state.decisions[2].depends_on = ["localB", "eventSilent"]
    context = capturing.run(initial)
    assert context.pending[0].depends_on == ("globalC1",)
    assert context.pending[1].depends_on == ("localB", "eventSilent")


def test_reference_rejection_and_stage_guards_preserve_capture_flags() -> None:
    initial = fixture()
    initial.characters[ActorId("C2")].mind.name = "Player"
    before = deepcopy(initial)
    pipe = Pipe.get(initial).validate_graph()
    with pytest.raises(ValueError, match="reserved"):
        pipe.capture_references()
    assert pipe.container.graph_checked
    assert pipe.container.references is None
    assert pipe.container.context is None
    assert initial == before
    with pytest.raises(RuntimeError):
        pipe.capture_scope()
    with pytest.raises(RuntimeError):
        Pipe().capture_scope()
    with pytest.raises(RuntimeError):
        Pipe.get(fixture()).capture_scope()
    with pytest.raises(RuntimeError):
        Pipe.get(fixture()).capture_references()
    with pytest.raises(RuntimeError):
        pipe.materialize()

"""Intrinsic occurrence evidence uses actual runs without consulting canonical state."""

from copy import deepcopy
from dataclasses import replace

import pytest
from test_physical_evidence_connections import evidence_case

from backend_logic.world.fronts.contracts import EventKind, FrontEvent
from backend_logic.world.fronts.events.validate import run as validating
from backend_logic.world.fronts.events.validate.contracts import Input
from backend_logic.world.fronts.events.validate.pipeline import Pipe
from backend_logic.world.fronts.events.witnessed import run as witnessing
from backend_logic.world.fronts.events.witnessed.contracts import Input as WitnessInput
from backend_logic.world.physical.contracts import PhysicalDimension, PhysicalKind, PhysicalState
from backend_logic.world.physical.receipts import PhysicalReceipt


class TextSubclass(str):
    pass


class IntegerSubclass(int):
    pass


class IdListSubclass(list[str]):
    pass


def malformed_events() -> list[FrontEvent]:
    event = evidence_case().fronts.events[1]
    malformed: list[FrontEvent] = []
    # Deliberate runtime corruption tests the in-process boundary without claiming
    # that invalid kwargs satisfy the statically typed dataclass constructor.
    for defect in range(18):
        candidate = deepcopy(event)
        match defect:
            case 0:
                object.__setattr__(candidate, "event_id", 1)
            case 1:
                candidate.event_id = TextSubclass("event")
            case 2:
                object.__setattr__(candidate, "origin_front_id", False)
            case 3:
                object.__setattr__(candidate, "affected_front_ids", ("front",))
            case 4:
                object.__setattr__(candidate, "affected_front_ids", list[None]((None,)))
            case 5:
                candidate.affected_front_ids = IdListSubclass(["front"])
            case 6:
                object.__setattr__(candidate, "event_kind", "attempt")
            case 7:
                object.__setattr__(candidate, "event_kind", TextSubclass("physical_outcome"))
            case 8:
                object.__setattr__(
                    candidate,
                    "physical_changes",
                    tuple[PhysicalReceipt, ...](event.physical_changes),
                )
            case 9:
                object.__setattr__(candidate, "physical_changes", list[FrontEvent]((event,)))
            case 10:
                object.__setattr__(candidate, "content", None)
            case 11:
                object.__setattr__(candidate, "public_reference", 4)
            case 12:
                object.__setattr__(candidate, "witness_ids", ("C1",))
            case 13:
                object.__setattr__(candidate, "witness_ids", list[bool]((False,)))
            case 14:
                object.__setattr__(candidate, "delivered_front_ids", None)
            case 15:
                object.__setattr__(candidate, "delivered_front_ids", list[int]((1,)))
            case 16:
                candidate.turn_number = True
            case 17:
                candidate.turn_number = IntegerSubclass(2)
        malformed.append(candidate)
    for defect in range(14):
        receipt = deepcopy(event.physical_changes[0])
        # Frozen receipts cannot be corrupted by normal assignment. This explicit
        # test-only bypass simulates an unvalidated extension returning malformed data.
        match defect:
            case 0:
                object.__setattr__(receipt, "change_kind", "attempt")
            case 1:
                object.__setattr__(receipt, "change_kind", TextSubclass("transition"))
            case 2:
                object.__setattr__(receipt, "entity_id", False)
            case 3:
                object.__setattr__(receipt, "key", None)
            case 4:
                object.__setattr__(receipt, "kind", "unknown")
            case 5:
                object.__setattr__(receipt, "kind", list[str](("passage",)))
            case 6:
                object.__setattr__(receipt, "dimension", "unknown")
            case 7:
                object.__setattr__(receipt, "dimension", list[str](("aperture",)))
            case 8:
                object.__setattr__(receipt, "from_state", False)
            case 9:
                object.__setattr__(receipt, "to_state", None)
            case 10:
                object.__setattr__(receipt, "update_id", 4)
            case 11:
                object.__setattr__(receipt, "transition_id", False)
            case 12:
                object.__setattr__(receipt, "turn_number", True)
            case 13:
                object.__setattr__(receipt, "turn_number", IntegerSubclass(2))
        malformed.append(replace(event, physical_changes=[receipt]))
    return malformed


@pytest.mark.parametrize("event", malformed_events())
def test_full_shape_refuses_wrong_types_without_mutation(event: FrontEvent) -> None:
    before = deepcopy(event)
    pipe = Pipe.get(Input(event))
    with pytest.raises(ValueError):
        pipe.validate_shape()
    assert not pipe.container.shape_checked and not pipe.container.receipts_checked
    assert event == before


def test_exact_event_type_is_required() -> None:
    initial = Input(evidence_case().fronts.events[1])
    object.__setattr__(initial, "event", "not-an-event")
    with pytest.raises(ValueError, match="Invalid event object"):
        validating.run(initial)


@pytest.mark.parametrize("turn", [-1, 0, 1])
def test_empty_receipt_event_does_not_gain_outer_counter_or_reference_guards(turn: int) -> None:
    event = replace(
        evidence_case().fronts.events[1],
        event_id="",
        public_reference="",
        content="",
        physical_changes=[],
        turn_number=turn,
    )
    before = deepcopy(event)
    validating.run(Input(event))
    assert event == before


@pytest.mark.parametrize(
    "kind", ["observation", "audible_speech", "identity_claim", "scene_change", "physical_outcome"]
)
def test_registration_event_kind_is_not_director_proposal_admission(kind: EventKind) -> None:
    event = evidence_case().fronts.events[1]
    registered = replace(
        event.physical_changes[0],
        change_kind="registration",
        from_state=None,
        transition_id=None,
    )
    event = replace(event, event_kind=kind, physical_changes=[registered])
    before = deepcopy(event)
    validating.run(Input(event))
    assert event == before


@pytest.mark.parametrize(
    ("kind", "dimension", "source", "target", "legal"),
    [
        ("actor", "vitality", "incapacitated", "active", True),
        ("actor", "vitality", "dead", "active", False),
        ("passage", "aperture", "closed", "open", True),
        ("passage", "aperture", "open", "closed", True),
        ("container", "security", "sealed", "unlocked", True),
        ("container", "security", "locked", "locked", False),
        ("structure", "integrity", "intact", "destroyed", True),
        ("structure", "integrity", "destroyed", "intact", False),
        ("object", "integrity", "damaged", "intact", False),
        ("passage", "traversability", "clear", "obstructed", True),
        ("passage", "traversability", "obstructed", "clear", True),
        ("object", "resource", "ready", "spent", True),
        ("object", "resource", "spent", "ready", False),
    ],
)
def test_closed_transition_edges_are_not_inferred_from_state_types(
    kind: PhysicalKind,
    dimension: PhysicalDimension,
    source: PhysicalState,
    target: PhysicalState,
    legal: bool,
) -> None:
    event = evidence_case().fronts.events[1]
    receipt = replace(
        event.physical_changes[0],
        kind=kind,
        dimension=dimension,
        from_state=source,
        to_state=target,
    )
    event = replace(event, physical_changes=[receipt])
    before = deepcopy(event)
    if legal:
        validating.run(Input(event))
    else:
        with pytest.raises(ValueError, match="actual legal physical outcome"):
            validating.run(Input(event))
    assert event == before


def test_shape_of_entire_event_precedes_first_receipt_semantics() -> None:
    event = evidence_case().fronts.events[1]
    event = replace(
        event,
        physical_changes=[replace(event.physical_changes[0], key=" ")],
    )
    object.__setattr__(event, "content", False)
    with pytest.raises(ValueError, match="event.content"):
        validating.run(Input(event))


def test_identity_then_turn_then_duplicate_then_kind_then_state_then_transition() -> None:
    event = evidence_case().fronts.events[1]
    receipt = event.physical_changes[0]
    cases = [
        (replace(receipt, key=" ", turn_number=0), "nonblank identities"),
        (replace(receipt, turn_number=0, kind="actor"), "positive event turn"),
        (replace(receipt, kind="actor", to_state="active"), "not allowed for its kind"),
        (replace(receipt, to_state="active", transition_id=None), "target state"),
        (replace(receipt, transition_id=None), "actual legal physical outcome"),
        (
            replace(receipt, change_kind="registration", from_state=None),
            "cannot declare a transition",
        ),
    ]
    for malformed, message in cases:
        candidate = replace(event, physical_changes=[malformed])
        with pytest.raises(ValueError, match=message):
            validating.run(Input(candidate))
    duplicate = replace(event, physical_changes=[receipt, replace(receipt, kind="actor")])
    with pytest.raises(ValueError, match="Duplicate physical write"):
        validating.run(Input(duplicate))


def test_bad_state_string_is_semantic_not_shape_rejection() -> None:
    event = evidence_case().fronts.events[1]
    receipt = replace(event.physical_changes[0], key=" ")
    object.__setattr__(receipt, "to_state", "imaginary")
    event = replace(event, physical_changes=[receipt])
    pipe = Pipe.get(Input(event)).validate_shape()
    assert pipe.container.shape_checked
    with pytest.raises(ValueError, match="nonblank identities"):
        pipe.validate_receipts()
    assert not pipe.container.receipts_checked


@pytest.mark.parametrize(
    "kind", ["observation", "audible_speech", "identity_claim", "scene_change"]
)
def test_transition_requires_physical_outcome(kind: EventKind) -> None:
    event = replace(evidence_case().fronts.events[1], event_kind=kind)
    with pytest.raises(ValueError, match="actual legal physical outcome"):
        validating.run(Input(event))


def test_witnessed_run_filters_hidden_and_duplicate_before_actual_intrinsic_validation() -> None:
    sample = evidence_case()
    old = sample.fronts.events[1]
    hidden = replace(
        sample.fronts.events[0], physical_changes=[replace(old.physical_changes[0], key="")]
    )
    duplicate = replace(old, physical_changes=[replace(old.physical_changes[0], key="")])
    events = [hidden, old, duplicate]
    before = deepcopy(events)
    result = witnessing.run(WitnessInput(events, sample.scope.viewer.routing_id))
    assert result == [old] and events == before
    result[0].physical_changes.clear()
    assert events == before


@pytest.mark.parametrize("field", ["from_state", "to_state"])
def test_unknown_state_survives_shape_but_never_full_intrinsic_validation(field: str) -> None:
    event = deepcopy(evidence_case().fronts.events[1])
    object.__setattr__(event.physical_changes[0], field, "imaginary")
    before = deepcopy(event)
    pipe = Pipe.get(Input(event)).validate_shape()
    assert pipe.container.shape_checked and not pipe.container.receipts_checked
    with pytest.raises(ValueError, match="target state|actual legal physical outcome"):
        pipe.validate_receipts()
    with pytest.raises(ValueError, match="target state|actual legal physical outcome"):
        validating.run(Input(event))
    assert event == before


def test_subclasses_do_not_satisfy_exact_dataclass_shape() -> None:
    class DerivedReceipt(PhysicalReceipt):
        pass

    class DerivedEvent(FrontEvent):
        pass

    event = evidence_case().fronts.events[1]
    receipt = event.physical_changes[0]
    inherited_receipt = DerivedReceipt(
        receipt.change_kind,
        receipt.entity_id,
        receipt.key,
        receipt.kind,
        receipt.dimension,
        receipt.from_state,
        receipt.to_state,
        receipt.update_id,
        receipt.transition_id,
        receipt.turn_number,
    )
    with pytest.raises(ValueError, match="Invalid physical receipt object"):
        validating.run(Input(replace(event, physical_changes=[inherited_receipt])))
    inherited_event = DerivedEvent(
        event.event_id,
        event.origin_front_id,
        event.affected_front_ids,
        event.event_kind,
        event.physical_changes,
        event.content,
        event.public_reference,
        event.witness_ids,
        event.delivered_front_ids,
        event.turn_number,
    )
    with pytest.raises(ValueError, match="Invalid event object"):
        validating.run(Input(inherited_event))


def test_missing_stage_is_runtime_error_not_domain_refusal() -> None:
    with pytest.raises(RuntimeError, match="requires input"):
        Pipe().validate_shape()
    with pytest.raises(RuntimeError, match="checked occurrence shape"):
        Pipe.get(Input(evidence_case().fronts.events[1])).validate_receipts()
    with pytest.raises(RuntimeError, match="has not completed"):
        Pipe().materialize()

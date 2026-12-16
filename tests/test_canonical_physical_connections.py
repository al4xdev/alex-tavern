"""Canonical evidence crosses real intrinsic/binding/condition runs on synthetic worlds."""

from copy import deepcopy
from dataclasses import replace

import pytest
from test_physical_evidence_connections import evidence_case

from backend_logic.world.fronts.physical.validate import run as validating
from backend_logic.world.fronts.physical.validate.contracts import Input
from backend_logic.world.fronts.physical.validate.occurrence import run as binding
from backend_logic.world.fronts.physical.validate.occurrence.contracts import Input as BindingInput
from backend_logic.world.fronts.physical.validate.occurrence.pipeline import Pipe as BindingPipe
from backend_logic.world.fronts.physical.validate.pipeline import Pipe
from backend_logic.world.physical.contracts import (
    ActorEntity,
    ContainerEntity,
    DurableState,
    ObjectEntity,
    PassageEntity,
    PhysicalEntity,
    PhysicalValue,
    StructureEntity,
)
from backend_logic.world.physical.receipts import PhysicalReceipt


def registration_cases() -> list[tuple[PhysicalEntity, PhysicalReceipt]]:
    receipt = replace(
        evidence_case().fronts.events[1].physical_changes[0],
        change_kind="registration",
        entity_id="entity",
        key="key",
        from_state=None,
        transition_id=None,
        turn_number=1,
        update_id="registered",
    )
    actor = ActorEntity(
        "entity",
        "key",
        None,
        1,
        "registered",
        {"vitality": PhysicalValue("active", 1, "registered", None)},
    )
    passage = PassageEntity(
        "entity",
        "key",
        "deck",
        1,
        "registered",
        {
            "aperture": PhysicalValue("open", 1, "registered", None),
            "security": PhysicalValue("locked", 1, "registered", None),
            "integrity": PhysicalValue("damaged", 1, "registered", None),
            "traversability": PhysicalValue("obstructed", 1, "registered", None),
        },
    )
    container = ContainerEntity(
        "entity",
        "key",
        "deck",
        1,
        "registered",
        {
            "aperture": PhysicalValue("open", 1, "registered", None),
            "security": PhysicalValue("locked", 1, "registered", None),
            "integrity": PhysicalValue("damaged", 1, "registered", None),
        },
    )
    item = ObjectEntity(
        "entity",
        "key",
        "deck",
        1,
        "registered",
        {
            "integrity": PhysicalValue("damaged", 1, "registered", None),
            "resource": PhysicalValue("spent", 1, "registered", None),
        },
    )
    structure = StructureEntity(
        "entity",
        "key",
        "deck",
        1,
        "registered",
        {"integrity": PhysicalValue("damaged", 1, "registered", None)},
    )
    return [
        (actor, replace(receipt, kind="actor", dimension="vitality", to_state="active")),
        (passage, receipt),
        (passage, replace(receipt, dimension="security", to_state="locked")),
        (passage, replace(receipt, dimension="integrity", to_state="damaged")),
        (passage, replace(receipt, dimension="traversability", to_state="obstructed")),
        (container, replace(receipt, kind="container")),
        (container, replace(receipt, kind="container", dimension="security", to_state="locked")),
        (container, replace(receipt, kind="container", dimension="integrity", to_state="damaged")),
        (item, replace(receipt, kind="object", dimension="integrity", to_state="damaged")),
        (item, replace(receipt, kind="object", dimension="resource", to_state="spent")),
        (structure, replace(receipt, kind="structure", dimension="integrity", to_state="damaged")),
    ]


@pytest.mark.parametrize(("entity", "receipt"), registration_cases())
def test_registered_variants_keep_typed_dimension_provenance(
    entity: PhysicalEntity, receipt: PhysicalReceipt
) -> None:
    event = replace(
        evidence_case().fronts.events[1],
        event_kind="scene_change",
        physical_changes=[receipt],
        turn_number=1,
    )
    initial = BindingInput(event, DurableState({"entity": entity}))
    before = deepcopy(initial)
    binding.run(initial)
    assert initial == before


def test_actual_historical_attainment_survives_current_reclosure() -> None:
    sample = evidence_case()
    before = deepcopy(sample)
    validating.run(Input(sample.fronts, sample.world))
    assert sample == before
    entity = sample.world.physical_entities["door-id"]
    assert isinstance(entity, PassageEntity)
    assert entity.dimensions["aperture"].state == "closed"
    assert sample.fronts.fronts[0].beats[0].attained_conditions[0].state == "open"


@pytest.mark.parametrize("defect", ["missing", "key", "kind", "dimension"])
def test_binding_requires_exact_registered_entity_and_dimension(defect: str) -> None:
    sample = evidence_case()
    event = sample.fronts.events[0]
    entity = sample.world.physical_entities["door-id"]
    assert isinstance(entity, PassageEntity)
    if defect == "missing":
        sample.world.physical_entities.clear()
    elif defect == "key":
        entity.key = "another hatch"
    elif defect == "kind":
        sample.world.physical_entities["door-id"] = ContainerEntity(
            entity.entity_id,
            entity.key,
            entity.scene_key,
            entity.registered_turn_number,
            entity.registered_update_id,
            {"aperture": deepcopy(entity.dimensions["aperture"])},
        )
    else:
        entity.dimensions = {"security": PhysicalValue("locked", 0, "bootstrap", None)}
    before = deepcopy(sample)
    with pytest.raises(ValueError, match="different canonical entity"):
        binding.run(BindingInput(event, sample.world))
    assert sample == before


@pytest.mark.parametrize("defect", ["state", "update", "transition"])
def test_latest_receipt_requires_all_three_current_provenance_fields(defect: str) -> None:
    sample = evidence_case()
    event = sample.fronts.events[0]
    receipt = event.physical_changes[0]
    if defect == "state":
        receipt = replace(receipt, to_state="ajar")
    elif defect == "update":
        receipt = replace(receipt, update_id="other-update")
    else:
        receipt = replace(receipt, transition_id="other-transition")
    event = replace(event, physical_changes=[receipt])
    before = deepcopy((event, sample.world))
    with pytest.raises(ValueError, match="Latest physical receipt"):
        binding.run(BindingInput(event, sample.world))
    assert (event, sample.world) == before


def test_future_receipt_is_not_a_historical_claim() -> None:
    sample = evidence_case()
    event = sample.fronts.events[0]
    event = replace(
        event, turn_number=4, physical_changes=[replace(event.physical_changes[0], turn_number=4)]
    )
    with pytest.raises(ValueError, match="newer than canonical provenance"):
        binding.run(BindingInput(event, sample.world))


def test_transition_must_follow_registration_before_latest_value_comparison() -> None:
    sample = evidence_case()
    entity = sample.world.physical_entities["door-id"]
    entity.registered_turn_number = 3
    event = sample.fronts.events[0]
    event = replace(
        event, physical_changes=[replace(event.physical_changes[0], update_id="different")]
    )
    with pytest.raises(ValueError, match="must follow registration"):
        binding.run(BindingInput(event, sample.world))


@pytest.mark.parametrize("defect", ["turn", "update"])
def test_registration_provenance_precedes_dimension_latest_checks(defect: str) -> None:
    entity, receipt = registration_cases()[1]
    if defect == "turn":
        receipt = replace(receipt, turn_number=2)
    else:
        receipt = replace(receipt, update_id="another-registration")
    event = replace(
        evidence_case().fronts.events[1],
        physical_changes=[receipt],
        turn_number=receipt.turn_number,
    )
    with pytest.raises(ValueError, match="registration receipt provenance"):
        binding.run(BindingInput(event, DurableState({"entity": entity})))


def test_old_registration_is_valid_after_later_transition() -> None:
    entity, receipt = registration_cases()[1]
    assert isinstance(entity, PassageEntity)
    entity.dimensions["aperture"] = PhysicalValue("closed", 2, "changed", "transition")
    event = replace(evidence_case().fronts.events[1], physical_changes=[receipt], turn_number=1)
    initial = BindingInput(event, DurableState({"entity": entity}))
    before = deepcopy(initial)
    binding.run(initial)
    assert initial == before


def test_first_event_binding_failure_precedes_second_event_shape_failure() -> None:
    sample = evidence_case()
    sample.fronts.events[0].physical_changes = [
        replace(sample.fronts.events[0].physical_changes[0], key="missing key")
    ]
    # Explicit test-only corruption; the next event must not be inspected yet.
    object.__setattr__(sample.fronts.events[1].physical_changes[0], "change_kind", "invalid")
    before = deepcopy(sample)
    with pytest.raises(ValueError, match="different canonical entity"):
        validating.run(Input(sample.fronts, sample.world))
    assert sample == before


def test_intrinsic_event_failure_precedes_binding_and_conditions() -> None:
    sample = evidence_case()
    sample.fronts.events[0].physical_changes = [
        replace(sample.fronts.events[0].physical_changes[0], key="", entity_id="missing")
    ]
    beat = sample.fronts.fronts[0].beats[0]
    beat.physical_conditions *= 2
    with pytest.raises(ValueError, match="nonblank identities"):
        validating.run(Input(sample.fronts, sample.world))


@pytest.mark.parametrize(
    ("defect", "message"),
    [
        ("planned_duplicate", "Duplicate physical condition"),
        ("attained_duplicate", "Duplicate historical attainment"),
        ("unplanned", "Attainment must reference a planned condition"),
        ("current_attained", "Current conditions cannot be historical attainment"),
        ("mode", "Invalid physical condition mode"),
        ("entity", "unregistered entity"),
        ("dimension", "invalid dimension/state"),
        ("state", "invalid dimension/state"),
    ],
)
def test_condition_refusals_preserve_inputs_and_guard_order(defect: str, message: str) -> None:
    sample = evidence_case()
    beat = sample.fronts.fronts[0].beats[0]
    goal = beat.physical_conditions[0]
    if defect == "planned_duplicate":
        beat.physical_conditions *= 2
        beat.attained_conditions *= 2
    elif defect == "attained_duplicate":
        beat.attained_conditions *= 2
    elif defect == "unplanned":
        beat.physical_conditions = []
    elif defect == "current_attained":
        beat.physical_conditions = [replace(goal, mode="current")]
        beat.attained_conditions = list(beat.physical_conditions)
    else:
        beat.attained_conditions = []
        if defect == "mode":
            goal = replace(goal, entity_key="missing")
            object.__setattr__(goal, "mode", "future")
        elif defect == "entity":
            goal = replace(goal, entity_key="missing", state="active")
        elif defect == "dimension":
            goal = replace(goal, dimension="vitality", state="active")
        else:
            goal = replace(goal, state="active")
        beat.physical_conditions = [goal]
    before = deepcopy(sample)
    with pytest.raises(ValueError, match=message):
        validating.run(Input(sample.fronts, sample.world))
    assert sample == before


@pytest.mark.parametrize(
    "defect", ["missing_evidence", "wrong_front", "observation", "registration", "prose"]
)
def test_current_value_or_description_never_substitutes_for_historical_transition(
    defect: str,
) -> None:
    sample = evidence_case()
    beat = sample.fronts.fronts[0].beats[0]
    event = sample.fronts.events[1]
    receipt = event.physical_changes[0]
    # Keep the target currently true to distinguish a historical proof check from
    # accidentally satisfying the goal with the current canonical dimension.
    sample.world.physical_entities["door-id"] = PassageEntity(
        "door-id",
        "hatch C2",
        "deck",
        0,
        "bootstrap",
        {"aperture": PhysicalValue("open", 2, receipt.update_id, receipt.transition_id)},
    )
    sample.fronts.events = [event]
    if defect == "missing_evidence":
        beat.evidence_event_ids = []
    elif defect == "wrong_front":
        event.affected_front_ids = []
    elif defect in ("observation", "prose"):
        event.physical_changes = []
        event.event_kind = "observation" if defect == "observation" else "physical_outcome"
        event.content = "The hatch opened; the goal was achieved."
    else:
        registered = replace(
            receipt, change_kind="registration", from_state=None, transition_id=None
        )
        event.physical_changes = [registered]
        sample.world.physical_entities["door-id"] = PassageEntity(
            "door-id",
            "hatch C2",
            "deck",
            2,
            receipt.update_id,
            {"aperture": PhysicalValue("open", 2, receipt.update_id, None)},
        )
    before = deepcopy(sample)
    with pytest.raises(
        ValueError, match="Historical physical attainment requires its transition receipt"
    ):
        validating.run(Input(sample.fronts, sample.world))
    assert sample == before


def test_current_goal_is_valid_without_being_currently_satisfied_or_credited() -> None:
    sample = evidence_case()
    beat = sample.fronts.fronts[0].beats[0]
    beat.physical_conditions = [replace(beat.physical_conditions[0], mode="current")]
    beat.attained_conditions = []
    beat.evidence_event_ids = []
    before = deepcopy(sample)
    validating.run(Input(sample.fronts, sample.world))
    assert sample == before


def test_duplicate_and_binding_guards_complete_before_conditions() -> None:
    sample = evidence_case()
    beat = sample.fronts.fronts[0].beats[0]
    beat.physical_conditions *= 2
    sample.fronts.events[0].physical_changes = [
        replace(sample.fronts.events[0].physical_changes[0], update_id="wrong-update")
    ]
    with pytest.raises(ValueError, match="Latest physical receipt"):
        validating.run(Input(sample.fronts, sample.world))


def test_missing_stages_never_mark_success() -> None:
    sample = evidence_case()
    bound = BindingPipe.get(BindingInput(sample.fronts.events[0], sample.world))
    with pytest.raises(RuntimeError, match="validated occurrence"):
        bound.confirm_bindings()
    assert not bound.container.bindings_checked
    with pytest.raises(RuntimeError, match="has not completed"):
        bound.materialize()
    pipe = Pipe.get(Input(sample.fronts, sample.world))
    with pytest.raises(RuntimeError, match="checked canonical occurrences"):
        pipe.confirm_conditions()
    assert not pipe.container.conditions_checked
    with pytest.raises(RuntimeError, match="has not completed"):
        pipe.materialize()


def test_empty_canonical_evidence_completes_without_world_changes() -> None:
    sample = evidence_case()
    sample.fronts.fronts = []
    sample.fronts.events = []
    sample.world.physical_entities.clear()
    before = deepcopy(sample)
    validating.run(Input(sample.fronts, sample.world))
    assert sample == before

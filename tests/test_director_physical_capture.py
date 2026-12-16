"""Scoped capture tests, not whole-registry admission or Source execution.

Malformed contexts below are explicitly diagnostics OUTSIDE caller admission
preconditions. Typed fixture construction is not a complete registry validator.
"""

from copy import deepcopy
from typing import Literal

import pytest
from physical_capture_fakes import physical_state

from backend_logic.roles.director.physical.capture.contracts import (
    CapturedContainer,
    CapturedValue,
    Input,
)
from backend_logic.roles.director.physical.capture.pipeline import Pipe
from backend_logic.roles.director.physical.capture.run import run
from backend_logic.sessions.state.contracts import SessionState
from backend_logic.world.characters.contracts import ActorId
from backend_logic.world.physical.contracts import (
    ApertureState,
    ContainerDimensions,
    ContainerEntity,
    IntegrityState,
    ObjectDimensions,
    ObjectEntity,
    PhysicalValue,
    ResourceState,
    SecurityState,
    StructureDimensions,
    StructureEntity,
)
from backend_logic.world.physical.receipts import PhysicalCondition


def initial(state: SessionState, owner: str | None = None) -> Input:
    return Input(
        state.revision, state.characters, state.scene, state.front_state, state.durable_state, owner
    )


@pytest.mark.parametrize("label", (" ", "\t", "Synthetic balcony"))
def test_invalid_front_labels_precede_owner_and_actor_errors_outside_admission(label: str) -> None:
    state = physical_state("populated-control")
    state.front_state.fronts[1].label = label
    state.characters[ActorId("C1")].mind.name = ""
    with pytest.raises(ValueError, match="Ambiguous public physical owner reference"):
        run(initial(state, "missing-owner"))


@pytest.mark.parametrize("owner", ("missing-owner", "frontA"))
def test_missing_or_inactive_owner_precedes_actor_error_outside_admission(owner: str) -> None:
    state = physical_state("populated-control")
    state.front_state.fronts[1].status = "suspended"
    state.characters[ActorId("C1")].mind.name = ""
    with pytest.raises(ValueError, match="requires an active captured owner"):
        run(initial(state, owner))


@pytest.mark.parametrize("name", (" ", "\t", "Synthetic Ada"))
def test_actor_blank_or_exact_duplicate_precedes_entity_error_outside_admission(name: str) -> None:
    state = physical_state("enriched-no-front")
    state.characters[ActorId("C2")].mind.name = name
    state.durable_state.physical_entities["C2"].key = "Synthetic Ada actor"
    with pytest.raises(ValueError, match="Ambiguous public physical actor reference"):
        run(initial(state))


def test_reserved_name_validation_is_late_body_child_outside_admission() -> None:
    state = physical_state("enriched-no-front")
    state.characters[ActorId("C2")].mind.name = "Player"
    state.durable_state.physical_entities["C2"].key = "Synthetic Ada actor"
    with pytest.raises(ValueError, match="Ambiguous public physical entity reference"):
        run(initial(state))
    state.durable_state.physical_entities["C2"].key = "Synthetic Bo actor"
    pipe = Pipe.get(initial(state)).index_fronts().select_owner().index_actors().index_entities()
    pipe.select_dimensions().capture_entities()
    assert pipe.container.entities_captured
    assert pipe.container.actors["Player"] == "C2"
    with pytest.raises(ValueError, match="Missing, ambiguous or reserved"):
        pipe.capture_bodies()


def test_scene_validation_is_late_body_child_outside_admission() -> None:
    state = physical_state("enriched-no-front")
    state.scene.present_characters.append(ActorId("unknown"))
    state.durable_state.physical_entities["C2"].key = "Synthetic Ada actor"
    with pytest.raises(ValueError, match="Ambiguous public physical entity reference"):
        run(initial(state))
    state.durable_state.physical_entities["C2"].key = "Synthetic Bo actor"
    with pytest.raises(ValueError, match="Unknown canonical actor reference"):
        run(initial(state))


def test_exact_whitespace_case_tags_and_unselected_owner_metadata() -> None:
    state = physical_state("populated-control")
    state.front_state.fronts[0].label = " Alcove "
    state.front_state.fronts[1].label = "alcove"
    state.characters[ActorId("C1")].mind.name = " Ada "
    state.characters[ActorId("C2")].mind.name = "ada"
    state.scene.physical_facts = {" Lamp ": "lit", "lamp": "unlit", "Weather": "clear"}
    state.revision = 4
    state.front_state.revision = 9
    result = run(initial(state, "frontA"))
    assert (result.game_revision, result.front_revision) == (4, 9)
    assert result.owner_front_reference == "alcove"
    assert result.actor_ids_by_name == ((" Ada ", ActorId("C1")), ("ada", ActorId("C2")))
    assert result.tag_keys == frozenset((" Lamp ", "lamp", "Weather"))
    assert run(initial(state)).owner_front_reference is None


@pytest.mark.parametrize("missing", ("entity", "dimension"))
def test_current_missing_canonical_reference_diagnostics_outside_admission(
    missing: Literal["entity", "dimension"],
) -> None:
    state = physical_state("enriched-focused-A")
    if missing == "entity":
        del state.durable_state.physical_entities["passage-id"]
    else:
        passage = state.durable_state.physical_entities["passage-id"]
        assert passage.kind == "passage"
        del passage.dimensions["aperture"]
    with pytest.raises(ValueError, match="Focused physical condition has no canonical reference"):
        run(initial(state, "frontA"))


def test_factref_spelling_diagnostic_outside_admission_and_first_active_beat() -> None:
    state = physical_state("enriched-focused-A")
    owner = state.front_state.fronts[1]
    suspended = deepcopy(owner.beats[0])
    suspended.beat_id = "suspended-before"
    suspended.status = "suspended"
    suspended.physical_conditions = [
        PhysicalCondition("Synthetic passage", "traversability", "clear", "current")
    ]
    owner.beats.insert(0, suspended)
    owner.fact_references = ["Synthetic passage.traversability", "passage-id.integrity"]
    result = run(initial(state, "frontA"))
    assert len(result.entities) == 1
    assert tuple(dimension for dimension, _ in result.entities[0].dimensions) == (
        "aperture",
        "security",
        "integrity",
    )
    assert result.required_reads == (("Synthetic passage", "aperture", "closed"),)
    # The public-key-shaped factref above is intentionally outside graph admission;
    # capture ignores it rather than normalizing it into a canonical ID.


def test_current_reads_keep_goal_order_repeats_and_attained_has_no_effect() -> None:
    # Repeated conflicting goals deliberately diagnose capture OUTSIDE graph
    # admission; this does not assert that such an owner is globally admissible.
    state = physical_state("enriched-focused-A")
    owner = state.front_state.fronts[1]
    owner.beats[0].physical_conditions = [
        PhysicalCondition("Synthetic passage", "security", "locked", "current"),
        PhysicalCondition("Synthetic passage", "aperture", "open", "current"),
        PhysicalCondition("Synthetic passage", "security", "sealed", "current"),
        PhysicalCondition("Synthetic passage", "traversability", "obstructed", "attained"),
    ]
    before = deepcopy(state)
    result = run(initial(state, "frontA"))
    assert result.required_reads == (
        ("Synthetic passage", "security", "unlocked"),
        ("Synthetic passage", "aperture", "closed"),
        ("Synthetic passage", "security", "unlocked"),
    )
    assert state == before and not owner.beats[0].attained_conditions
    assert tuple(dimension for dimension, _ in result.entities[0].dimensions) == (
        "aperture",
        "security",
        "integrity",
        "traversability",
    )


def test_partial_container_security_projection_does_not_require_canonical_aperture() -> None:
    state = physical_state("enriched-focused-A")
    state.durable_state.physical_entities["chest-id"] = ContainerEntity(
        "chest-id",
        "Chest",
        "Synthetic elsewhere",
        0,
        "synthetic-registration",
        ContainerDimensions(
            aperture=PhysicalValue[ApertureState]("closed", 0, "synthetic-registration", None),
            security=PhysicalValue[SecurityState]("locked", 0, "synthetic-registration", None),
        ),
    )
    owner = state.front_state.fronts[1]
    owner.fact_references = ["chest-id.security"]
    owner.beats[0].physical_conditions = []
    result = run(initial(state, "frontA"))
    assert result.entities == (
        CapturedContainer(
            "chest-id",
            "Chest",
            "Synthetic elsewhere",
            0,
            "synthetic-registration",
            (
                (
                    "security",
                    CapturedValue[SecurityState]("locked", 0, "synthetic-registration", None),
                ),
            ),
        ),
    )
    assert result.required_reads == ()


@pytest.mark.parametrize("focused", (False, True))
def test_all_five_variants_preserve_entity_dimension_order_and_detachment(focused: bool) -> None:
    state = physical_state("enriched-focused-A" if focused else "enriched-no-front")
    entities = state.durable_state.physical_entities
    entities["chest-id"] = ContainerEntity(
        "chest-id",
        "Chest",
        state.scene.location,
        0,
        "synthetic-registration",
        ContainerDimensions(
            security=PhysicalValue[SecurityState]("locked", 0, "synthetic-registration", None),
            integrity=PhysicalValue[IntegrityState]("intact", 0, "synthetic-registration", None),
            aperture=PhysicalValue[ApertureState]("closed", 0, "synthetic-registration", None),
        ),
    )
    entities["tool-id"] = ObjectEntity(
        "tool-id",
        "Tool",
        state.scene.location,
        0,
        "synthetic-registration",
        ObjectDimensions(
            resource=PhysicalValue[ResourceState]("ready", 0, "synthetic-registration", None),
            integrity=PhysicalValue[IntegrityState]("intact", 0, "synthetic-registration", None),
        ),
    )
    entities["wall-id"] = StructureEntity(
        "wall-id",
        "Wall",
        state.scene.location,
        0,
        "synthetic-registration",
        StructureDimensions(
            integrity=PhysicalValue[IntegrityState]("intact", 0, "synthetic-registration", None)
        ),
    )
    passage = entities["passage-id"]
    assert passage.kind == "passage"
    aperture = passage.dimensions.pop("aperture")
    passage.dimensions["aperture"] = aperture
    if focused:
        owner = state.front_state.fronts[1]
        owner.fact_references = []
        owner.beats[0].physical_conditions = [
            PhysicalCondition("Wall", "integrity", "damaged", "current"),
            PhysicalCondition("Tool", "resource", "spent", "current"),
            PhysicalCondition("Tool", "integrity", "damaged", "current"),
            PhysicalCondition("Chest", "aperture", "open", "current"),
            PhysicalCondition("Chest", "security", "unlocked", "current"),
            PhysicalCondition("Chest", "integrity", "damaged", "current"),
            PhysicalCondition("Synthetic passage", "traversability", "obstructed", "current"),
            PhysicalCondition("Synthetic passage", "aperture", "open", "current"),
            PhysicalCondition("Synthetic passage", "security", "locked", "current"),
            PhysicalCondition("Synthetic passage", "integrity", "damaged", "current"),
            PhysicalCondition("Synthetic Ada actor", "vitality", "incapacitated", "current"),
        ]
    before = deepcopy(state)
    result = run(initial(state, "frontA" if focused else None))
    if focused:
        assert result.required_reads == (
            ("Wall", "integrity", "intact"),
            ("Tool", "resource", "ready"),
            ("Tool", "integrity", "intact"),
            ("Chest", "aperture", "closed"),
            ("Chest", "security", "locked"),
            ("Chest", "integrity", "intact"),
            ("Synthetic passage", "traversability", "clear"),
            ("Synthetic passage", "aperture", "closed"),
            ("Synthetic passage", "security", "unlocked"),
            ("Synthetic passage", "integrity", "intact"),
            ("Synthetic Ada actor", "vitality", "active"),
        )
    else:
        assert result.required_reads == ()
    assert tuple(entity.kind for entity in result.entities) == (
        "actor",
        "passage",
        "container",
        "object",
        "structure",
    )
    assert tuple(entity.key for entity in result.entities) == (
        "Synthetic Ada actor",
        "Synthetic passage",
        "Chest",
        "Tool",
        "Wall",
    )
    assert tuple(tuple(dim for dim, _ in entity.dimensions) for entity in result.entities) == (
        ("vitality",),
        ("security", "integrity", "traversability", "aperture"),
        ("security", "integrity", "aperture"),
        ("resource", "integrity"),
        ("integrity",),
    )
    snapshot = deepcopy(result)
    assert state == before
    aperture.state = "open"
    aperture.updated_turn_number = 7
    aperture.updated_update_id = "later-update"
    aperture.updated_transition_id = "later-transition"
    entities.clear()
    assert result == snapshot


def test_scoped_noninitial_provenance_is_preserved_without_registry_admission_claim() -> None:
    # This middle-stage diagnostic supplies typed values, not an admitted event
    # graph: capture must copy provenance rather than manufacture or validate it.
    state = physical_state("enriched-no-front")
    passage = state.durable_state.physical_entities["passage-id"]
    assert passage.kind == "passage"
    passage.registered_turn_number = 3
    passage.registered_update_id = "register-3"
    passage.dimensions["aperture"] = PhysicalValue[ApertureState](
        "ajar", 7, "update-7", "transition-7"
    )
    result = run(initial(state))
    captured = result.entities[1]
    assert (captured.registered_turn_number, captured.registered_update_id) == (3, "register-3")
    assert captured.dimensions[0] == (
        "aperture",
        CapturedValue[ApertureState]("ajar", 7, "update-7", "transition-7"),
    )

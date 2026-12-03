from copy import deepcopy
from typing import Self

from ..admit import run as admitting_world
from ..admit.contracts import Input as AdmitInput
from ..contracts import (
    ActorEntity,
    ApertureState,
    ContainerEntity,
    DurableState,
    IntegrityState,
    ObjectEntity,
    PassageEntity,
    PhysicalDimension,
    PhysicalEntity,
    PhysicalState,
    PhysicalTransition,
    PhysicalValue,
    ResourceState,
    SecurityState,
    StructureEntity,
    TraversabilityState,
    VitalityState,
)
from ..vocabulary import STATES, TRANSITIONS
from .container import Container, Stage
from .contracts import Input, PhysicalTransitionRejectionError


def _validate_transition_shape(transition: PhysicalTransition) -> None:
    for label, value in (
        ("ID", transition.transition_id),
        ("entity ID", transition.entity_id),
        ("key", transition.key),
        ("update ID", transition.update_id),
        ("source state", transition.from_state),
        ("target state", transition.to_state),
    ):
        if not isinstance(value, str):
            raise PhysicalTransitionRejectionError(f"Physical transition {label} must be a string.")
    if transition.dimension not in STATES:
        raise PhysicalTransitionRejectionError(
            f"Unknown physical state dimension: {transition.dimension!r}."
        )
    if type(transition.turn_number) is not int or transition.turn_number < 0:
        raise PhysicalTransitionRejectionError(
            "Physical transition turn must be a non-negative integer."
        )


def _current_dimension(
    entity: PhysicalEntity, dimension: PhysicalDimension
) -> (
    PhysicalValue[VitalityState]
    | PhysicalValue[ApertureState]
    | PhysicalValue[SecurityState]
    | PhysicalValue[IntegrityState]
    | PhysicalValue[TraversabilityState]
    | PhysicalValue[ResourceState]
    | None
):
    if dimension == "vitality" and isinstance(entity, ActorEntity):
        return entity.dimensions["vitality"]
    if dimension == "aperture" and isinstance(entity, (PassageEntity, ContainerEntity)):
        return entity.dimensions.get("aperture")
    if dimension == "security" and isinstance(entity, (PassageEntity, ContainerEntity)):
        return entity.dimensions.get("security")
    if dimension == "integrity" and isinstance(
        entity, (PassageEntity, ContainerEntity, ObjectEntity, StructureEntity)
    ):
        return entity.dimensions.get("integrity")
    if dimension == "traversability" and isinstance(entity, PassageEntity):
        return entity.dimensions.get("traversability")
    if dimension == "resource" and isinstance(entity, ObjectEntity):
        return entity.dimensions.get("resource")
    return None


def _apply_to_dimension[S: PhysicalState](
    pv: PhysicalValue[S],
    to_state: S,
    turn_number: int,
    update_id: str,
    transition_id: str,
) -> None:
    pv.state = to_state
    pv.updated_turn_number = turn_number
    pv.updated_update_id = update_id
    pv.updated_transition_id = transition_id


def _validate_and_apply_transition(
    candidate: DurableState,
    transition: PhysicalTransition,
    expected_turn_number: int,
) -> None:
    _validate_transition_shape(transition)
    if transition.turn_number != expected_turn_number:
        raise PhysicalTransitionRejectionError(
            "Physical transition turn does not match the current beat."
        )
    entity = candidate.physical_entities.get(transition.entity_id)
    if entity is None:
        raise PhysicalTransitionRejectionError(
            f"Physical entity does not exist: {transition.entity_id!r}."
        )
    if entity.key != transition.key:
        raise PhysicalTransitionRejectionError("Physical transition key does not match its entity.")
    pv = _current_dimension(entity, transition.dimension)
    if pv is None:
        raise PhysicalTransitionRejectionError(
            "Physical transition dimension is not registered for its entity."
        )
    if transition.turn_number <= pv.updated_turn_number:
        raise PhysicalTransitionRejectionError("Physical transition provenance is stale.")
    if not transition.update_id.strip():
        raise PhysicalTransitionRejectionError("Physical transition update ID cannot be empty.")
    if not transition.transition_id.strip():
        raise PhysicalTransitionRejectionError("Physical transition ID cannot be empty.")
    if transition.update_id == pv.updated_update_id:
        raise PhysicalTransitionRejectionError(
            "Physical transition update ID was already applied to this dimension."
        )
    if transition.transition_id == pv.updated_transition_id:
        raise PhysicalTransitionRejectionError(
            "Physical transition ID was already applied to this dimension."
        )
    if pv.state != transition.from_state:
        raise PhysicalTransitionRejectionError("Physical transition source state is not current.")
    if transition.from_state == transition.to_state:
        raise PhysicalTransitionRejectionError(
            "Physical transition cannot repeat the current state."
        )
    vocab = STATES[transition.dimension]
    if transition.from_state not in vocab or transition.to_state not in vocab:
        raise PhysicalTransitionRejectionError(f"Invalid {transition.dimension} state transition.")
    # Narrow against the entity's exact dimension value type
    if (
        isinstance(entity, ActorEntity)
        and transition.dimension == "vitality"
        and transition.from_state in ("active", "incapacitated", "dead")
        and transition.to_state in ("active", "incapacitated", "dead")
    ):
        from_v: VitalityState = transition.from_state
        to_v: VitalityState = transition.to_state
        if (from_v, to_v) not in TRANSITIONS["vitality"]:
            raise PhysicalTransitionRejectionError("Illegal vitality transition.")
        _apply_to_dimension(
            entity.dimensions["vitality"],
            to_v,
            transition.turn_number,
            transition.update_id,
            transition.transition_id,
        )
        return
    if (
        isinstance(entity, (PassageEntity, ContainerEntity))
        and transition.dimension == "aperture"
        and transition.from_state in ("closed", "ajar", "open")
        and transition.to_state in ("closed", "ajar", "open")
    ):
        from_a: ApertureState = transition.from_state
        to_a: ApertureState = transition.to_state
        if (from_a, to_a) not in TRANSITIONS["aperture"]:
            raise PhysicalTransitionRejectionError("Illegal aperture transition.")
        _apply_to_dimension(
            entity.dimensions["aperture"],
            to_a,
            transition.turn_number,
            transition.update_id,
            transition.transition_id,
        )
        return
    if (
        isinstance(entity, (PassageEntity, ContainerEntity))
        and transition.dimension == "security"
        and transition.from_state in ("unlocked", "locked", "sealed")
        and transition.to_state in ("unlocked", "locked", "sealed")
    ):
        from_s: SecurityState = transition.from_state
        to_s: SecurityState = transition.to_state
        if (from_s, to_s) not in TRANSITIONS["security"]:
            raise PhysicalTransitionRejectionError("Illegal security transition.")
        _apply_to_dimension(
            entity.dimensions["security"],
            to_s,
            transition.turn_number,
            transition.update_id,
            transition.transition_id,
        )
        return
    if (
        isinstance(entity, (PassageEntity, ContainerEntity, ObjectEntity, StructureEntity))
        and transition.dimension == "integrity"
        and transition.from_state in ("intact", "damaged", "destroyed")
        and transition.to_state in ("intact", "damaged", "destroyed")
    ):
        from_i: IntegrityState = transition.from_state
        to_i: IntegrityState = transition.to_state
        if (from_i, to_i) not in TRANSITIONS["integrity"]:
            raise PhysicalTransitionRejectionError("Illegal integrity transition.")
        _apply_to_dimension(
            entity.dimensions["integrity"],
            to_i,
            transition.turn_number,
            transition.update_id,
            transition.transition_id,
        )
        return
    if (
        isinstance(entity, PassageEntity)
        and transition.dimension == "traversability"
        and transition.from_state in ("clear", "obstructed")
        and transition.to_state in ("clear", "obstructed")
    ):
        from_t: TraversabilityState = transition.from_state
        to_t: TraversabilityState = transition.to_state
        if (from_t, to_t) not in TRANSITIONS["traversability"]:
            raise PhysicalTransitionRejectionError("Illegal traversability transition.")
        _apply_to_dimension(
            entity.dimensions["traversability"],
            to_t,
            transition.turn_number,
            transition.update_id,
            transition.transition_id,
        )
        return
    if (
        isinstance(entity, ObjectEntity)
        and transition.dimension == "resource"
        and transition.from_state in ("ready", "spent")
        and transition.to_state in ("ready", "spent")
    ):
        from_r: ResourceState = transition.from_state
        to_r: ResourceState = transition.to_state
        if (from_r, to_r) not in TRANSITIONS["resource"]:
            raise PhysicalTransitionRejectionError("Illegal resource transition.")
        _apply_to_dimension(
            entity.dimensions["resource"],
            to_r,
            transition.turn_number,
            transition.update_id,
            transition.transition_id,
        )
        return
    raise PhysicalTransitionRejectionError(
        f"Illegal {transition.dimension} transition: "
        f"{transition.from_state!r} -> {transition.to_state!r}."
    )


class Pipe:
    def __init__(self) -> None:
        self.container = Container()

    @classmethod
    def get(cls, initial: Input) -> Self:
        pipe = cls()
        pipe.container.input = initial
        return pipe

    def _require(self, stage: Stage) -> None:
        if self.container.stage != stage:
            raise RuntimeError(f"Physical-transition step requires stage {stage}")

    def apply_batch(self) -> Self:
        self._require("empty")
        initial = self.container.input
        if initial is None:
            raise RuntimeError("Physical transition batch requires input")
        if type(initial.expected_turn_number) is not int or initial.expected_turn_number < 0:
            raise PhysicalTransitionRejectionError(
                "Expected physical transition turn must be a non-negative integer."
            )
        candidate = deepcopy(initial.world)
        for entity in initial.registrations:
            if entity.entity_id in candidate.physical_entities:
                raise ValueError(f"Physical entity already registered: {entity.entity_id!r}.")
            candidate.physical_entities[entity.entity_id] = deepcopy(entity)
        admitting_world.run(AdmitInput(candidate, initial.character_ids))
        for transition in initial.transitions:
            _validate_and_apply_transition(candidate, transition, initial.expected_turn_number)
        self.container.world = candidate
        self.container.stage = "applied"
        return self

    def admit(self) -> Self:
        self._require("applied")
        initial, world = self.container.input, self.container.world
        if initial is None or world is None:
            raise RuntimeError("Physical transition admission requires applied world")
        admitting_world.run(AdmitInput(world, initial.character_ids))
        self.container.stage = "admitted"
        return self

    def materialize(self) -> DurableState:
        self._require("admitted")
        if self.container.world is None:
            raise RuntimeError("Physical transition batch has not completed admission")
        return self.container.world

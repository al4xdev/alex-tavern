"""Canonical physical contracts with closed kinds/dimensions; candidates remain unadmitted.

The vocabulary and required/allowed dimensions come from durable_state.py. These
Python declarations do not choose a persisted version or execute transition policy.
"""

from dataclasses import dataclass, field
from typing import Literal, NotRequired, TypedDict

type PhysicalKind = Literal["actor", "passage", "container", "object", "structure"]
type PhysicalDimension = Literal[
    "vitality", "aperture", "security", "integrity", "traversability", "resource"
]
type VitalityState = Literal["active", "incapacitated", "dead"]
type ApertureState = Literal["closed", "ajar", "open"]
type SecurityState = Literal["unlocked", "locked", "sealed"]
type IntegrityState = Literal["intact", "damaged", "destroyed"]
type TraversabilityState = Literal["clear", "obstructed"]
type ResourceState = Literal["ready", "spent"]
type PhysicalState = (
    VitalityState
    | ApertureState
    | SecurityState
    | IntegrityState
    | TraversabilityState
    | ResourceState
)


@dataclass
class PhysicalValue[State: PhysicalState]:
    state: State
    updated_turn_number: int
    updated_update_id: str
    updated_transition_id: str | None


class ActorDimensions(TypedDict):
    vitality: PhysicalValue[VitalityState]


class PassageDimensions(TypedDict, total=False):
    aperture: PhysicalValue[ApertureState]
    security: PhysicalValue[SecurityState]
    integrity: PhysicalValue[IntegrityState]
    traversability: PhysicalValue[TraversabilityState]


class ContainerDimensions(TypedDict):
    aperture: PhysicalValue[ApertureState]
    security: NotRequired[PhysicalValue[SecurityState]]
    integrity: NotRequired[PhysicalValue[IntegrityState]]


class ObjectDimensions(TypedDict):
    integrity: PhysicalValue[IntegrityState]
    resource: NotRequired[PhysicalValue[ResourceState]]


class StructureDimensions(TypedDict):
    integrity: PhysicalValue[IntegrityState]


@dataclass
class PhysicalIdentity:
    entity_id: str
    key: str
    scene_key: str | None
    registered_turn_number: int
    registered_update_id: str


@dataclass
class ActorEntity(PhysicalIdentity):
    dimensions: ActorDimensions
    kind: Literal["actor"] = field(default="actor", init=False)


@dataclass
class PassageEntity(PhysicalIdentity):
    dimensions: PassageDimensions
    kind: Literal["passage"] = field(default="passage", init=False)


@dataclass
class ContainerEntity(PhysicalIdentity):
    dimensions: ContainerDimensions
    kind: Literal["container"] = field(default="container", init=False)


@dataclass
class ObjectEntity(PhysicalIdentity):
    dimensions: ObjectDimensions
    kind: Literal["object"] = field(default="object", init=False)


@dataclass
class StructureEntity(PhysicalIdentity):
    dimensions: StructureDimensions
    kind: Literal["structure"] = field(default="structure", init=False)


type PhysicalEntity = ActorEntity | PassageEntity | ContainerEntity | ObjectEntity | StructureEntity


@dataclass(frozen=True)
class PhysicalTransition:
    """Unadmitted proposal; raw state strings may be rejected by physical admission.

    Do not annotate a proposed result as already canonical or treat it as an event
    that happened. Temporal legality, authority and current-state agreement still
    require validation; closed canonical types alone do not establish these facts.
    """

    transition_id: str
    entity_id: str
    key: str
    dimension: PhysicalDimension
    from_state: str
    to_state: str
    turn_number: int
    update_id: str


@dataclass
class DurableState:
    # Arbitrary entity IDs form a typed map; each value has a closed known record shape.
    # This fresh-state default does not authorize missing fields in a persisted codec.
    physical_entities: dict[str, PhysicalEntity] = field(default_factory=dict)

"""Private detached physical projection, distinct from the admitted canonical registry.

Source copies/prunes mutable entity maps. Here frozen records/tuples preserve the
same values/order without reusing canonical entity types: a selected subset may
omit a dimension mandatory on the full entity. No whole-context model rendering.
"""

from dataclasses import dataclass, field
from typing import Literal

from backend_logic.roles.director.bodies.capture.contracts import CapturedBody
from backend_logic.world.characters.contracts import ActorId, Character
from backend_logic.world.fronts.contracts import FrontState
from backend_logic.world.physical.contracts import (
    ApertureState,
    DurableState,
    IntegrityState,
    PhysicalState,
    ResourceState,
    SecurityState,
    TraversabilityState,
    VitalityState,
)
from backend_logic.world.scene.contracts import Scene


@dataclass(frozen=True, repr=False)
class Input:
    """Caller supplies admitted graph/cast/registry/provenance and closed vocabulary.

    Capturing selected values is NOT a registry validator, world effect or receipt.
    Control ownership and history do not enter this boundary.
    """

    game_revision: int
    characters: dict[ActorId, Character]
    scene: Scene
    front_state: FrontState
    durable_state: DurableState
    front_id: str | None


@dataclass(frozen=True)
class CapturedValue[State: PhysicalState]:
    state: State
    updated_turn_number: int
    updated_update_id: str
    updated_transition_id: str | None


type VitalityDimension = tuple[Literal["vitality"], CapturedValue[VitalityState]]
type ApertureDimension = tuple[Literal["aperture"], CapturedValue[ApertureState]]
type SecurityDimension = tuple[Literal["security"], CapturedValue[SecurityState]]
type IntegrityDimension = tuple[Literal["integrity"], CapturedValue[IntegrityState]]
type TraversabilityDimension = tuple[Literal["traversability"], CapturedValue[TraversabilityState]]
type ResourceDimension = tuple[Literal["resource"], CapturedValue[ResourceState]]
type PassageDimension = (
    ApertureDimension | SecurityDimension | IntegrityDimension | TraversabilityDimension
)
type ContainerDimension = ApertureDimension | SecurityDimension | IntegrityDimension
type ObjectDimension = IntegrityDimension | ResourceDimension


@dataclass(frozen=True)
class CapturedIdentity:
    entity_id: str
    key: str
    scene_key: str | None
    registered_turn_number: int
    registered_update_id: str


@dataclass(frozen=True)
class CapturedActor(CapturedIdentity):
    dimensions: tuple[VitalityDimension, ...]
    kind: Literal["actor"] = field(default="actor", init=False)


@dataclass(frozen=True)
class CapturedPassage(CapturedIdentity):
    dimensions: tuple[PassageDimension, ...]
    kind: Literal["passage"] = field(default="passage", init=False)


@dataclass(frozen=True)
class CapturedContainer(CapturedIdentity):
    dimensions: tuple[ContainerDimension, ...]
    kind: Literal["container"] = field(default="container", init=False)


@dataclass(frozen=True)
class CapturedObject(CapturedIdentity):
    dimensions: tuple[ObjectDimension, ...]
    kind: Literal["object"] = field(default="object", init=False)


@dataclass(frozen=True)
class CapturedStructure(CapturedIdentity):
    dimensions: tuple[IntegrityDimension, ...]
    kind: Literal["structure"] = field(default="structure", init=False)


type CapturedEntity = (
    CapturedActor | CapturedPassage | CapturedContainer | CapturedObject | CapturedStructure
)
type RequiredRead = (
    tuple[str, Literal["vitality"], VitalityState]
    | tuple[str, Literal["aperture"], ApertureState]
    | tuple[str, Literal["security"], SecurityState]
    | tuple[str, Literal["integrity"], IntegrityState]
    | tuple[str, Literal["traversability"], TraversabilityState]
    | tuple[str, Literal["resource"], ResourceState]
)


@dataclass(frozen=True, repr=False)
class PhysicalContext:
    game_revision: int
    front_revision: int
    owner_front_id: str | None
    owner_front_reference: str | None
    scene_key: str
    entities: tuple[CapturedEntity, ...]
    required_reads: tuple[RequiredRead, ...]
    actor_ids_by_name: tuple[tuple[str, ActorId], ...]
    tag_keys: frozenset[str]
    bodies: tuple[CapturedBody, ...]

from dataclasses import dataclass, field

from backend_logic.roles.director.bodies.capture.contracts import CapturedBody
from backend_logic.world.characters.contracts import ActorId
from backend_logic.world.fronts.contracts import FrontBeat, NarrativeFront
from backend_logic.world.physical.contracts import PhysicalDimension, PhysicalEntity

from .contracts import (
    CapturedEntity,
    ContainerDimension,
    Input,
    IntegrityDimension,
    ObjectDimension,
    PassageDimension,
    RequiredRead,
    VitalityDimension,
)


@dataclass
class Container:
    input: Input | None = None
    labels: dict[str, str] = field(default_factory=dict)
    fronts_indexed: bool = False
    owner: NarrativeFront | None = None
    owner_selected: bool = False
    actors: dict[str, ActorId] = field(default_factory=dict)
    actors_indexed: bool = False
    entities: dict[str, PhysicalEntity] = field(default_factory=dict)
    entities_indexed: bool = False
    beat: FrontBeat | None = None
    allowed_dimensions: dict[str, set[PhysicalDimension]] = field(default_factory=dict)
    required_reads: list[RequiredRead] = field(default_factory=list)
    dimensions_selected: bool = False
    actor_dimensions: list[VitalityDimension] = field(default_factory=list)
    passage_dimensions: list[PassageDimension] = field(default_factory=list)
    container_dimensions: list[ContainerDimension] = field(default_factory=list)
    object_dimensions: list[ObjectDimension] = field(default_factory=list)
    structure_dimensions: list[IntegrityDimension] = field(default_factory=list)
    captured: list[CapturedEntity] = field(default_factory=list)
    entities_captured: bool = False
    bodies: tuple[CapturedBody, ...] | None = None

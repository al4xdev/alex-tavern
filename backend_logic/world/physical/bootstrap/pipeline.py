from typing import Self

from backend_logic.catalog.scenarios.contracts import PhysicalEntityDefinition

from ..admit import run as admitting
from ..admit.contracts import Input as AdmitInput
from ..contracts import (
    ActorDimensions,
    ActorEntity,
    ApertureState,
    ContainerDimensions,
    ContainerEntity,
    DurableState,
    IntegrityState,
    ObjectDimensions,
    ObjectEntity,
    PassageDimensions,
    PassageEntity,
    PhysicalEntity,
    PhysicalState,
    PhysicalValue,
    ResourceState,
    SecurityState,
    StructureDimensions,
    StructureEntity,
    TraversabilityState,
    VitalityState,
)
from ..vocabulary import DIMENSIONS
from .container import Container, Stage
from .contracts import Input


def _vitality(state: str) -> VitalityState:
    match state:
        case "active" | "incapacitated" | "dead":
            return state
    raise ValueError(f"Invalid vitality state: {state!r}.")


def _aperture(state: str) -> ApertureState:
    match state:
        case "closed" | "ajar" | "open":
            return state
    raise ValueError(f"Invalid aperture state: {state!r}.")


def _security(state: str) -> SecurityState:
    match state:
        case "unlocked" | "locked" | "sealed":
            return state
    raise ValueError(f"Invalid security state: {state!r}.")


def _integrity(state: str) -> IntegrityState:
    match state:
        case "intact" | "damaged" | "destroyed":
            return state
    raise ValueError(f"Invalid integrity state: {state!r}.")


def _traversability(state: str) -> TraversabilityState:
    match state:
        case "clear" | "obstructed":
            return state
    raise ValueError(f"Invalid traversability state: {state!r}.")


def _resource(state: str) -> ResourceState:
    match state:
        case "ready" | "spent":
            return state
    raise ValueError(f"Invalid resource state: {state!r}.")


def _build_entity(item: PhysicalEntityDefinition) -> PhysicalEntity:
    update_id = f"scenario-bootstrap:{item.entity_id}"
    allowed = DIMENSIONS[item.kind]
    for dim in item.dimensions:
        if dim not in allowed:
            raise ValueError(f"Dimension {dim!r} is not allowed for kind {item.kind!r}.")

    def req_vitality() -> PhysicalValue[VitalityState]:
        if "vitality" not in item.dimensions:
            raise ValueError("Actor requires vitality dimension.")
        return PhysicalValue(_vitality(item.dimensions["vitality"]), 0, update_id, None)

    def req_aperture() -> PhysicalValue[ApertureState]:
        if "aperture" not in item.dimensions:
            raise ValueError("Entity requires aperture dimension.")
        return PhysicalValue(_aperture(item.dimensions["aperture"]), 0, update_id, None)

    def req_integrity() -> PhysicalValue[IntegrityState]:
        if "integrity" not in item.dimensions:
            raise ValueError("Entity requires integrity dimension.")
        return PhysicalValue(_integrity(item.dimensions["integrity"]), 0, update_id, None)

    def pv[S: PhysicalState](state: S) -> PhysicalValue[S]:
        return PhysicalValue(state, 0, update_id, None)

    identity = (item.entity_id, item.key, item.scene_key, 0, update_id)
    dims = item.dimensions
    match item.kind:
        case "actor":
            return ActorEntity(*identity, ActorDimensions(vitality=req_vitality()))
        case "passage":
            if not dims:
                raise ValueError("Passage requires at least one physical dimension.")
            passage: PassageDimensions = {}
            if "aperture" in dims:
                passage["aperture"] = pv(_aperture(dims["aperture"]))
            if "security" in dims:
                passage["security"] = pv(_security(dims["security"]))
            if "integrity" in dims:
                passage["integrity"] = pv(_integrity(dims["integrity"]))
            if "traversability" in dims:
                passage["traversability"] = pv(_traversability(dims["traversability"]))
            return PassageEntity(*identity, passage)
        case "container":
            container = ContainerDimensions(aperture=req_aperture())
            if "security" in dims:
                container["security"] = pv(_security(dims["security"]))
            if "integrity" in dims:
                container["integrity"] = pv(_integrity(dims["integrity"]))
            return ContainerEntity(*identity, container)
        case "object":
            obj = ObjectDimensions(integrity=req_integrity())
            if "resource" in dims:
                obj["resource"] = pv(_resource(dims["resource"]))
            return ObjectEntity(*identity, obj)
        case "structure":
            return StructureEntity(*identity, StructureDimensions(integrity=req_integrity()))


def _entity_id(entity: PhysicalEntity) -> str:
    return entity.entity_id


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
            raise RuntimeError(f"Physical bootstrap requires stage {stage}")

    def parse_entities(self) -> Self:
        self._require("empty")
        initial = self.container.input
        if initial is None:
            raise RuntimeError("Physical bootstrap requires input")
        self.container.entities = [_build_entity(item) for item in initial.manifest]
        self.container.stage = "built"
        return self

    def register_and_admit(self) -> Self:
        self._require("built")
        initial, entities = self.container.input, self.container.entities
        if initial is None or entities is None:
            raise RuntimeError("Physical bootstrap admission requires parsed entities")
        world = DurableState(physical_entities={})
        for entity in sorted(entities, key=_entity_id):
            if entity.entity_id in world.physical_entities:
                raise ValueError("Duplicate physical entity ID in scenario bootstrap.")
            world.physical_entities[entity.entity_id] = entity
        admitting.run(AdmitInput(world, initial.character_ids))
        self.container.world = world
        self.container.stage = "admitted"
        return self

    def materialize(self) -> DurableState:
        self._require("admitted")
        if self.container.world is None:
            raise RuntimeError("Physical bootstrap has not completed admission")
        return self.container.world

"""Durable physical state, receipts and conditions (Source durable_state.py 99-142,
models.py 645-672, narrative_fronts.py 23-42).

Entity wire carries `kind` and exactly the dimensions its kind requires/allows; a map key
must equal its `entity_id` (Source rejected a mismatch, S20 case 5m). States, dimensions
and kinds are closed vocabularies here, although the Source wire typed receipt/condition
states as plain strings (checked later by its validators). Transition legality and
actor-identity admission remain with the owning validators.

Divergences: the Source applied `int()` to turn numbers; D requires JSON integers. Entity
dimensions are encoded in vocabulary order, not the registration order the Source kept.
"""

from collections.abc import Callable
from typing import Literal

from backend_logic.storage.files import JsonValue
from backend_logic.storage.wire import Fields, WireError, array
from backend_logic.world.physical.contracts import (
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
    PhysicalDimension,
    PhysicalEntity,
    PhysicalKind,
    PhysicalState,
    PhysicalValue,
    ResourceState,
    SecurityState,
    StructureDimensions,
    StructureEntity,
    TraversabilityState,
    VitalityState,
)
from backend_logic.world.physical.receipts import PhysicalCondition, PhysicalReceipt
from backend_logic.world.physical.vocabulary import DIMENSIONS

from . import Wire

ENTITY = (
    "entity_id",
    "key",
    "kind",
    "scene_key",
    "registered_turn_number",
    "registered_update_id",
    "dimensions",
)
VALUE = ("state", "updated_turn_number", "updated_update_id", "updated_transition_id")
RECEIPT = (
    "change_kind",
    "entity_id",
    "key",
    "kind",
    "dimension",
    "from_state",
    "to_state",
    "update_id",
    "transition_id",
    "turn_number",
)
CONDITION = ("entity_key", "dimension", "state", "mode")


def _vitality(value: str, path: str) -> VitalityState:
    match value:
        case "active" | "incapacitated" | "dead":
            return value
    raise WireError(f"{path} must be a vitality state")


def _aperture(value: str, path: str) -> ApertureState:
    match value:
        case "closed" | "ajar" | "open":
            return value
    raise WireError(f"{path} must be an aperture state")


def _security(value: str, path: str) -> SecurityState:
    match value:
        case "unlocked" | "locked" | "sealed":
            return value
    raise WireError(f"{path} must be a security state")


def _integrity(value: str, path: str) -> IntegrityState:
    match value:
        case "intact" | "damaged" | "destroyed":
            return value
    raise WireError(f"{path} must be an integrity state")


def _traversability(value: str, path: str) -> TraversabilityState:
    match value:
        case "clear" | "obstructed":
            return value
    raise WireError(f"{path} must be a traversability state")


def _resource(value: str, path: str) -> ResourceState:
    match value:
        case "ready" | "spent":
            return value
    raise WireError(f"{path} must be a resource state")


def _state(value: str, path: str) -> PhysicalState:
    for read in (_vitality, _aperture, _security, _integrity, _traversability, _resource):
        try:
            return read(value, path)
        except WireError:
            continue
    raise WireError(f"{path} must be a physical state")


def _kind(value: str, path: str) -> PhysicalKind:
    match value:
        case "actor" | "passage" | "container" | "object" | "structure":
            return value
    raise WireError(f"{path} must be a physical kind")


def _dimension(value: str, path: str) -> PhysicalDimension:
    match value:
        case "vitality" | "aperture" | "security" | "integrity" | "traversability" | "resource":
            return value
    raise WireError(f"{path} must be a physical dimension")


def _value[S: PhysicalState](
    value: JsonValue, path: str, read: Callable[[str, str], S]
) -> PhysicalValue[S]:
    fields = Fields(value, path, VALUE)
    return PhysicalValue(
        read(fields.string("state"), fields.at("state")),
        fields.integer("updated_turn_number"),
        fields.string("updated_update_id"),
        fields.optional_string("updated_transition_id"),
    )


def _encode_value[S: PhysicalState](value: PhysicalValue[S]) -> Wire:
    return {
        "state": value.state,
        "updated_turn_number": value.updated_turn_number,
        "updated_update_id": value.updated_update_id,
        "updated_transition_id": value.updated_transition_id,
    }


def decode_entity(value: JsonValue, path: str) -> PhysicalEntity:
    fields = Fields(value, path, ENTITY)
    kind = _kind(fields.string("kind"), fields.at("kind"))
    raw = fields.obj("dimensions")
    where = fields.at("dimensions")
    for name in raw:
        if _dimension(name, f"{where}.{name}") not in DIMENSIONS[kind]:
            raise WireError(f"{where}.{name} is not allowed for its kind")

    def required[S: PhysicalState](name: str, read: Callable[[str, str], S]) -> PhysicalValue[S]:
        if name not in raw:
            raise WireError(f"{where}.{name} is missing")
        return _value(raw[name], f"{where}.{name}", read)

    identity = (
        fields.string("entity_id"),
        fields.string("key"),
        fields.optional_string("scene_key"),
        fields.integer("registered_turn_number"),
        fields.string("registered_update_id"),
    )
    match kind:
        case "actor":
            return ActorEntity(*identity, ActorDimensions(vitality=required("vitality", _vitality)))
        case "passage":
            passage: PassageDimensions = {}
            if "aperture" in raw:
                passage["aperture"] = required("aperture", _aperture)
            if "security" in raw:
                passage["security"] = required("security", _security)
            if "integrity" in raw:
                passage["integrity"] = required("integrity", _integrity)
            if "traversability" in raw:
                passage["traversability"] = required("traversability", _traversability)
            return PassageEntity(*identity, passage)
        case "container":
            container = ContainerDimensions(aperture=required("aperture", _aperture))
            if "security" in raw:
                container["security"] = required("security", _security)
            if "integrity" in raw:
                container["integrity"] = required("integrity", _integrity)
            return ContainerEntity(*identity, container)
        case "object":
            item = ObjectDimensions(integrity=required("integrity", _integrity))
            if "resource" in raw:
                item["resource"] = required("resource", _resource)
            return ObjectEntity(*identity, item)
        case "structure":
            return StructureEntity(
                *identity, StructureDimensions(integrity=required("integrity", _integrity))
            )


def _encode_dimensions(value: PhysicalEntity) -> Wire:
    out: Wire = {}
    match value:
        case ActorEntity():
            out["vitality"] = _encode_value(value.dimensions["vitality"])
        case PassageEntity():
            dimensions = value.dimensions
            if "aperture" in dimensions:
                out["aperture"] = _encode_value(dimensions["aperture"])
            if "security" in dimensions:
                out["security"] = _encode_value(dimensions["security"])
            if "integrity" in dimensions:
                out["integrity"] = _encode_value(dimensions["integrity"])
            if "traversability" in dimensions:
                out["traversability"] = _encode_value(dimensions["traversability"])
        case ContainerEntity():
            out["aperture"] = _encode_value(value.dimensions["aperture"])
            if "security" in value.dimensions:
                out["security"] = _encode_value(value.dimensions["security"])
            if "integrity" in value.dimensions:
                out["integrity"] = _encode_value(value.dimensions["integrity"])
        case ObjectEntity():
            out["integrity"] = _encode_value(value.dimensions["integrity"])
            if "resource" in value.dimensions:
                out["resource"] = _encode_value(value.dimensions["resource"])
        case StructureEntity():
            out["integrity"] = _encode_value(value.dimensions["integrity"])
    return out


def encode_entity(value: PhysicalEntity) -> Wire:
    return {
        "entity_id": value.entity_id,
        "key": value.key,
        "kind": value.kind,
        "scene_key": value.scene_key,
        "registered_turn_number": value.registered_turn_number,
        "registered_update_id": value.registered_update_id,
        "dimensions": _encode_dimensions(value),
    }


def decode_durable_state(value: JsonValue, path: str) -> DurableState:
    fields = Fields(value, path, ("physical_entities",))
    where = fields.at("physical_entities")
    entities: dict[str, PhysicalEntity] = {}
    for key, item in fields.obj("physical_entities").items():
        entity = decode_entity(item, f"{where}.{key}")
        if entity.entity_id != key:
            raise WireError(f"{where}.{key} does not match its entity_id")
        entities[key] = entity
    return DurableState(entities)


def encode_durable_state(value: DurableState) -> Wire:
    return {
        "physical_entities": {
            key: encode_entity(item) for key, item in value.physical_entities.items()
        }
    }


def decode_receipt(value: JsonValue, path: str) -> PhysicalReceipt:
    fields = Fields(value, path, RECEIPT)
    change: Literal["registration", "transition"]
    match fields.string("change_kind"):
        case "registration" | "transition" as admitted:
            change = admitted
        case _:
            raise WireError(f"{fields.at('change_kind')} must be registration or transition")
    before = fields.optional_string("from_state")
    return PhysicalReceipt(
        change,
        fields.string("entity_id"),
        fields.string("key"),
        _kind(fields.string("kind"), fields.at("kind")),
        _dimension(fields.string("dimension"), fields.at("dimension")),
        None if before is None else _state(before, fields.at("from_state")),
        _state(fields.string("to_state"), fields.at("to_state")),
        fields.string("update_id"),
        fields.optional_string("transition_id"),
        fields.integer("turn_number"),
    )


def encode_receipt(value: PhysicalReceipt) -> Wire:
    return {
        "change_kind": value.change_kind,
        "entity_id": value.entity_id,
        "key": value.key,
        "kind": value.kind,
        "dimension": value.dimension,
        "from_state": value.from_state,
        "to_state": value.to_state,
        "update_id": value.update_id,
        "transition_id": value.transition_id,
        "turn_number": value.turn_number,
    }


def decode_condition(value: JsonValue, path: str) -> PhysicalCondition:
    fields = Fields(value, path, CONDITION)
    mode: Literal["current", "attained"]
    match fields.string("mode"):
        case "current" | "attained" as admitted:
            mode = admitted
        case _:
            raise WireError(f"{fields.at('mode')} must be current or attained")
    return PhysicalCondition(
        fields.string("entity_key"),
        _dimension(fields.string("dimension"), fields.at("dimension")),
        _state(fields.string("state"), fields.at("state")),
        mode,
    )


def encode_condition(value: PhysicalCondition) -> Wire:
    return {
        "entity_key": value.entity_key,
        "dimension": value.dimension,
        "state": value.state,
        "mode": value.mode,
    }


def decode_conditions(value: JsonValue, path: str) -> list[PhysicalCondition]:
    return [
        decode_condition(item, f"{path}[{index}]") for index, item in enumerate(array(value, path))
    ]

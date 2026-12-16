from typing import Self

from backend_logic.world.physical.contracts import (
    ActorEntity,
    ApertureState,
    ContainerEntity,
    IntegrityState,
    ObjectEntity,
    PassageEntity,
    PhysicalDimension,
    PhysicalEntity,
    PhysicalValue,
    ResourceState,
    SecurityState,
    StructureEntity,
    TraversabilityState,
    VitalityState,
)

from ....events.validate import run as validating
from ....events.validate.contracts import Input as EventInput
from .container import Container
from .contracts import Input


def _dimension_value(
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
    # Each branch keeps the dimension-specific value type; absent optional dimensions
    # and dimensions owned by another kind both mean no canonical binding.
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


class Pipe:
    def __init__(self) -> None:
        self.container = Container()

    @classmethod
    def get(cls, initial: Input) -> Self:
        pipe = cls()
        pipe.container.input = initial
        return pipe

    def validate_occurrence(self) -> Self:
        if self.container.input is None:
            raise RuntimeError("Physical evidence requires occurrence and canonical world")
        validating.run(EventInput(self.container.input.event))
        self.container.occurrence_checked = True
        return self

    def confirm_bindings(self) -> Self:
        """Require validated occurrence; source front_physical_conditions54–79.

        Each receipt must match registered entity id/key/kind/dimension. Registration
        turn/update equals registration provenance; transitions strictly follow it.
        Receipt cannot be newer than dimension provenance. If SAME turn, value,
        update_id AND transition_id match; older receipts need not equal current
        value. Use closed entity variants/typed dimensions, not a generic domain
        dict/cast. Requires an admitted canonical physical registry; read-only; ValueError on
        refusal; set bindings_checked. No witness/privacy inference.
        """
        if self.container.input is None or not self.container.occurrence_checked:
            raise RuntimeError("Canonical binding requires a validated occurrence")
        for receipt in self.container.input.event.physical_changes:
            entity = self.container.input.world.physical_entities.get(receipt.entity_id)
            if entity is None or entity.key != receipt.key or entity.kind != receipt.kind:
                raise ValueError("Physical receipt references a different canonical entity")
            value = _dimension_value(entity, receipt.dimension)
            if value is None:
                raise ValueError("Physical receipt references a different canonical entity")
            if receipt.change_kind == "registration":
                if (
                    receipt.turn_number != entity.registered_turn_number
                    or receipt.update_id != entity.registered_update_id
                ):
                    raise ValueError("Physical registration receipt provenance does not match")
            elif receipt.turn_number <= entity.registered_turn_number:
                raise ValueError("Physical transition receipt must follow registration")
            if receipt.turn_number > value.updated_turn_number:
                raise ValueError("Physical receipt is newer than canonical provenance")
            if receipt.turn_number == value.updated_turn_number and (
                receipt.to_state != value.state
                or receipt.update_id != value.updated_update_id
                or receipt.transition_id != value.updated_transition_id
            ):
                raise ValueError("Latest physical receipt does not match canonical provenance")
        self.container.bindings_checked = True
        return self

    def materialize(self) -> None:
        if not self.container.occurrence_checked or not self.container.bindings_checked:
            raise RuntimeError("Canonical occurrence evidence validation has not completed")

from typing import Self

from ..contracts import (
    ActorEntity,
    ContainerEntity,
    ObjectEntity,
    PassageEntity,
    PhysicalEntity,
    StructureEntity,
)
from .container import Container
from .contracts import Input

type Provenance = tuple[int, str, str | None]


def _provenance(entity: PhysicalEntity) -> list[Provenance]:
    """(updated turn, update id, transition id) of every declared dimension value."""
    values: list[Provenance] = []
    match entity:
        case ActorEntity():
            item = entity.dimensions["vitality"]
            values.append(
                (item.updated_turn_number, item.updated_update_id, item.updated_transition_id)
            )
        case PassageEntity():
            dimensions = entity.dimensions
            if "aperture" in dimensions:
                a = dimensions["aperture"]
                values.append((a.updated_turn_number, a.updated_update_id, a.updated_transition_id))
            if "security" in dimensions:
                s = dimensions["security"]
                values.append((s.updated_turn_number, s.updated_update_id, s.updated_transition_id))
            if "integrity" in dimensions:
                i = dimensions["integrity"]
                values.append((i.updated_turn_number, i.updated_update_id, i.updated_transition_id))
            if "traversability" in dimensions:
                t = dimensions["traversability"]
                values.append((t.updated_turn_number, t.updated_update_id, t.updated_transition_id))
        case ContainerEntity():
            a = entity.dimensions["aperture"]
            values.append((a.updated_turn_number, a.updated_update_id, a.updated_transition_id))
            if "security" in entity.dimensions:
                s = entity.dimensions["security"]
                values.append((s.updated_turn_number, s.updated_update_id, s.updated_transition_id))
            if "integrity" in entity.dimensions:
                i = entity.dimensions["integrity"]
                values.append((i.updated_turn_number, i.updated_update_id, i.updated_transition_id))
        case ObjectEntity():
            i = entity.dimensions["integrity"]
            values.append((i.updated_turn_number, i.updated_update_id, i.updated_transition_id))
            if "resource" in entity.dimensions:
                r = entity.dimensions["resource"]
                values.append((r.updated_turn_number, r.updated_update_id, r.updated_transition_id))
        case StructureEntity():
            i = entity.dimensions["integrity"]
            values.append((i.updated_turn_number, i.updated_update_id, i.updated_transition_id))
    return values


class Pipe:
    def __init__(self) -> None:
        self.container = Container()

    @classmethod
    def get(cls, initial: Input) -> Self:
        pipe = cls()
        pipe.container.input = initial
        return pipe

    def check_entities(self) -> Self:
        """Source register_physical_entity per entity, minus what the types already close."""
        initial = self.container.input
        if initial is None:
            raise RuntimeError("Physical admission requires a registry")
        for stored_id, entity in initial.world.physical_entities.items():
            if stored_id != entity.entity_id:
                raise ValueError("Physical entity map key does not match its entity ID.")
            if not entity.entity_id.strip():
                raise ValueError("Physical entity ID cannot be empty.")
            if not entity.key.strip():
                raise ValueError("Physical entity key cannot be empty.")
            if entity.kind != "actor" and not (entity.scene_key or "").strip():
                raise ValueError(f"Physical {entity.kind} requires a scene key.")
            if entity.kind == "actor" and entity.scene_key is not None:
                raise ValueError("Actor location belongs to the position domain.")
            if entity.registered_turn_number < 0:
                raise ValueError(
                    "Physical entity registration turn must be a non-negative integer."
                )
            if not entity.registered_update_id.strip():
                raise ValueError("Physical entity registration update ID cannot be empty.")
            values = _provenance(entity)
            # Only a passage can type-check with no dimension at all.
            if not values:
                raise ValueError("Physical entity must declare at least one dimension.")
            for turn, update_id, transition_id in values:
                if turn < entity.registered_turn_number:
                    raise ValueError("Physical value update turn precedes entity registration.")
                if not update_id.strip():
                    raise ValueError("Physical value update ID cannot be empty.")
                if transition_id is None:
                    if (
                        turn != entity.registered_turn_number
                        or update_id != entity.registered_update_id
                    ):
                        raise ValueError(
                            "Untransitioned physical value provenance is inconsistent."
                        )
                else:
                    if turn == entity.registered_turn_number:
                        raise ValueError(
                            "Physical transition must follow entity registration turn."
                        )
                    if not transition_id.strip():
                        raise ValueError("Physical value transition ID cannot be empty.")
        self.container.entities_checked = True
        return self

    def check_keys(self) -> Self:
        initial = self.container.input
        if initial is None or not self.container.entities_checked:
            raise RuntimeError("Key uniqueness requires checked entities")
        seen: set[str] = set()
        for entity in initial.world.physical_entities.values():
            # Message without the key value: keys are authored scene prose.
            if entity.key in seen:
                raise ValueError("Physical entity key already exists.")
            seen.add(entity.key)
        self.container.keys_checked = True
        return self

    def check_actors(self) -> Self:
        """Actor entities cover the cast uniformly or not at all (validate_actor_entity_ids)."""
        initial = self.container.input
        if initial is None or not self.container.keys_checked:
            raise RuntimeError("Actor coverage requires unique keys")
        actors = {
            entity.entity_id
            for entity in initial.world.physical_entities.values()
            if entity.kind == "actor"
        }
        if actors - initial.character_ids:
            raise ValueError("Physical actor entities lack canonical characters.")
        if actors and initial.character_ids - actors:
            raise ValueError("Physical actor entities must cover every character uniformly.")
        self.container.actors_checked = True
        return self

    def materialize(self) -> None:
        if not self.container.actors_checked:
            raise RuntimeError("Physical admission has not completed")

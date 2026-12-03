from typing import Self

from backend_logic.roles.director.bodies.capture import run as bodies
from backend_logic.roles.director.bodies.capture.contracts import Input as BodyInput
from backend_logic.world.physical.contracts import (
    ActorEntity,
    ContainerEntity,
    ObjectEntity,
    PassageEntity,
    StructureEntity,
)

from .container import Container
from .contracts import (
    CapturedActor,
    CapturedContainer,
    CapturedObject,
    CapturedPassage,
    CapturedStructure,
    CapturedValue,
    Input,
    PhysicalContext,
)


class Pipe:
    def __init__(self) -> None:
        self.container = Container()

    @classmethod
    def get(cls, initial: Input) -> Self:
        pipe = cls()
        pipe.container.input = initial
        return pipe

    def index_fronts(self) -> Self:
        """Require input; exact nonblank unique labels before owner selection."""
        if self.container.input is None:
            raise RuntimeError("Physical front index requires input")
        for front in self.container.input.front_state.fronts:
            if not front.label.strip() or front.label in self.container.labels:
                raise ValueError("Ambiguous public physical owner reference")
            self.container.labels[front.label] = front.front_id
        self.container.fronts_indexed = True
        return self

    def select_owner(self) -> Self:
        """Require indexed labels; supplied owner must exist and be active, or None."""
        if self.container.input is None or not self.container.fronts_indexed:
            raise RuntimeError("Physical owner selection requires front index")
        self.container.owner = next(
            (
                front
                for front in self.container.input.front_state.fronts
                if front.front_id == self.container.input.front_id
            ),
            None,
        )
        if self.container.input.front_id is not None and (
            self.container.owner is None or self.container.owner.status != "active"
        ):
            raise ValueError("Physical proposal requires an active captured owner")
        self.container.owner_selected = True
        return self

    def index_actors(self) -> Self:
        """Require owner selection; all cast exact mind names, reject blank/duplicate.

        Full References/scene admission remains in the later body child, as Source.
        """
        if self.container.input is None or not self.container.owner_selected:
            raise RuntimeError("Physical actor index requires owner selection")
        for identity, actor in self.container.input.characters.items():
            name = actor.mind.name
            if not name.strip() or name in self.container.actors:
                raise ValueError("Ambiguous public physical actor reference")
            self.container.actors[name] = identity
        self.container.actors_indexed = True
        return self

    def index_entities(self) -> Self:
        """Require actor index; unique public entity keys, keeping canonical order."""
        if self.container.input is None or not self.container.actors_indexed:
            raise RuntimeError("Physical entity index requires actor index")
        for entity in self.container.input.durable_state.physical_entities.values():
            if entity.key in self.container.entities:
                raise ValueError("Ambiguous public physical entity reference")
            self.container.entities[entity.key] = entity
        self.container.entities_indexed = True
        return self

    def select_dimensions(self) -> Self:
        """Require entity index; facts/goals or scene/presence, current-state reads only."""
        if self.container.input is None or not self.container.entities_indexed:
            raise RuntimeError("Physical dimension selection requires entity index")
        self.container.beat = (
            next((beat for beat in self.container.owner.beats if beat.status == "active"), None)
            if self.container.owner is not None
            else None
        )
        for entity in self.container.entities.values():
            if self.container.owner is None and not (
                entity.scene_key == self.container.input.scene.location
                or (
                    entity.kind == "actor"
                    and entity.entity_id in self.container.input.scene.present_characters
                )
            ):
                continue
            self.container.allowed_dimensions[entity.key] = set()
            for dimension in entity.dimensions:
                if self.container.owner is not None and (
                    f"{entity.entity_id}.{dimension}" not in self.container.owner.fact_references
                ):
                    continue
                # TypedDict iteration yields str; keep the closed vocabulary explicit.
                if dimension == "vitality":
                    self.container.allowed_dimensions[entity.key].add("vitality")
                elif dimension == "aperture":
                    self.container.allowed_dimensions[entity.key].add("aperture")
                elif dimension == "security":
                    self.container.allowed_dimensions[entity.key].add("security")
                elif dimension == "integrity":
                    self.container.allowed_dimensions[entity.key].add("integrity")
                elif dimension == "traversability":
                    self.container.allowed_dimensions[entity.key].add("traversability")
                elif dimension == "resource":
                    self.container.allowed_dimensions[entity.key].add("resource")
        if self.container.beat is not None:
            for goal in self.container.beat.physical_conditions:
                self.container.allowed_dimensions.setdefault(goal.entity_key, set()).add(
                    goal.dimension
                )
                if goal.mode != "current":
                    continue
                required_entity = self.container.entities.get(goal.entity_key)
                if required_entity is None or goal.dimension not in tuple(
                    required_entity.dimensions
                ):
                    raise ValueError("Focused physical condition has no canonical reference")
                # Read the canonical value, never the goal target; preserve goal order/repeats.
                if isinstance(required_entity, ActorEntity) and goal.dimension == "vitality":
                    self.container.required_reads.append(
                        (
                            required_entity.key,
                            "vitality",
                            required_entity.dimensions["vitality"].state,
                        )
                    )
                elif (
                    isinstance(required_entity, (PassageEntity, ContainerEntity))
                    and goal.dimension == "aperture"
                ):
                    self.container.required_reads.append(
                        (
                            required_entity.key,
                            "aperture",
                            required_entity.dimensions["aperture"].state,
                        )
                    )
                elif (
                    isinstance(required_entity, (PassageEntity, ContainerEntity))
                    and goal.dimension == "security"
                ):
                    self.container.required_reads.append(
                        (
                            required_entity.key,
                            "security",
                            required_entity.dimensions["security"].state,
                        )
                    )
                elif (
                    isinstance(
                        required_entity,
                        (PassageEntity, ContainerEntity, ObjectEntity, StructureEntity),
                    )
                    and goal.dimension == "integrity"
                ):
                    self.container.required_reads.append(
                        (
                            required_entity.key,
                            "integrity",
                            required_entity.dimensions["integrity"].state,
                        )
                    )
                elif (
                    isinstance(required_entity, PassageEntity)
                    and goal.dimension == "traversability"
                ):
                    self.container.required_reads.append(
                        (
                            required_entity.key,
                            "traversability",
                            required_entity.dimensions["traversability"].state,
                        )
                    )
                elif isinstance(required_entity, ObjectEntity) and goal.dimension == "resource":
                    self.container.required_reads.append(
                        (
                            required_entity.key,
                            "resource",
                            required_entity.dimensions["resource"].state,
                        )
                    )
        self.container.dimensions_selected = True
        return self

    def capture_entities(self) -> Self:
        """Require selected dimensions; detach nonempty subsets, preserve typed pairs/order."""
        if self.container.input is None or not self.container.dimensions_selected:
            raise RuntimeError("Physical entity capture requires selected dimensions")
        for entity in self.container.entities.values():
            if not self.container.allowed_dimensions.get(entity.key):
                continue
            # Iterate canonical insertion order, not a preferred dimension list.
            if entity.kind == "actor":
                self.container.actor_dimensions = []
                for dimension in entity.dimensions:
                    if (
                        dimension == "vitality"
                        and dimension in self.container.allowed_dimensions[entity.key]
                    ):
                        vitality = entity.dimensions["vitality"]
                        self.container.actor_dimensions.append(
                            (
                                "vitality",
                                CapturedValue(
                                    vitality.state,
                                    vitality.updated_turn_number,
                                    vitality.updated_update_id,
                                    vitality.updated_transition_id,
                                ),
                            )
                        )
                self.container.captured.append(
                    CapturedActor(
                        entity.entity_id,
                        entity.key,
                        entity.scene_key,
                        entity.registered_turn_number,
                        entity.registered_update_id,
                        tuple(self.container.actor_dimensions),
                    )
                )
            elif entity.kind == "passage":
                self.container.passage_dimensions = []
                for dimension in entity.dimensions:
                    if dimension not in self.container.allowed_dimensions[entity.key]:
                        continue
                    if dimension == "aperture":
                        aperture = entity.dimensions["aperture"]
                        self.container.passage_dimensions.append(
                            (
                                "aperture",
                                CapturedValue(
                                    aperture.state,
                                    aperture.updated_turn_number,
                                    aperture.updated_update_id,
                                    aperture.updated_transition_id,
                                ),
                            )
                        )
                    elif dimension == "security":
                        security = entity.dimensions["security"]
                        self.container.passage_dimensions.append(
                            (
                                "security",
                                CapturedValue(
                                    security.state,
                                    security.updated_turn_number,
                                    security.updated_update_id,
                                    security.updated_transition_id,
                                ),
                            )
                        )
                    elif dimension == "integrity":
                        integrity = entity.dimensions["integrity"]
                        self.container.passage_dimensions.append(
                            (
                                "integrity",
                                CapturedValue(
                                    integrity.state,
                                    integrity.updated_turn_number,
                                    integrity.updated_update_id,
                                    integrity.updated_transition_id,
                                ),
                            )
                        )
                    elif dimension == "traversability":
                        traversability = entity.dimensions["traversability"]
                        self.container.passage_dimensions.append(
                            (
                                "traversability",
                                CapturedValue(
                                    traversability.state,
                                    traversability.updated_turn_number,
                                    traversability.updated_update_id,
                                    traversability.updated_transition_id,
                                ),
                            )
                        )
                self.container.captured.append(
                    CapturedPassage(
                        entity.entity_id,
                        entity.key,
                        entity.scene_key,
                        entity.registered_turn_number,
                        entity.registered_update_id,
                        tuple(self.container.passage_dimensions),
                    )
                )
            elif entity.kind == "container":
                self.container.container_dimensions = []
                for dimension in entity.dimensions:
                    if dimension not in self.container.allowed_dimensions[entity.key]:
                        continue
                    if dimension == "aperture":
                        aperture = entity.dimensions["aperture"]
                        self.container.container_dimensions.append(
                            (
                                "aperture",
                                CapturedValue(
                                    aperture.state,
                                    aperture.updated_turn_number,
                                    aperture.updated_update_id,
                                    aperture.updated_transition_id,
                                ),
                            )
                        )
                    elif dimension == "security":
                        security = entity.dimensions["security"]
                        self.container.container_dimensions.append(
                            (
                                "security",
                                CapturedValue(
                                    security.state,
                                    security.updated_turn_number,
                                    security.updated_update_id,
                                    security.updated_transition_id,
                                ),
                            )
                        )
                    elif dimension == "integrity":
                        integrity = entity.dimensions["integrity"]
                        self.container.container_dimensions.append(
                            (
                                "integrity",
                                CapturedValue(
                                    integrity.state,
                                    integrity.updated_turn_number,
                                    integrity.updated_update_id,
                                    integrity.updated_transition_id,
                                ),
                            )
                        )
                self.container.captured.append(
                    CapturedContainer(
                        entity.entity_id,
                        entity.key,
                        entity.scene_key,
                        entity.registered_turn_number,
                        entity.registered_update_id,
                        tuple(self.container.container_dimensions),
                    )
                )
            elif entity.kind == "object":
                self.container.object_dimensions = []
                for dimension in entity.dimensions:
                    if dimension not in self.container.allowed_dimensions[entity.key]:
                        continue
                    if dimension == "integrity":
                        integrity = entity.dimensions["integrity"]
                        self.container.object_dimensions.append(
                            (
                                "integrity",
                                CapturedValue(
                                    integrity.state,
                                    integrity.updated_turn_number,
                                    integrity.updated_update_id,
                                    integrity.updated_transition_id,
                                ),
                            )
                        )
                    elif dimension == "resource":
                        resource = entity.dimensions["resource"]
                        self.container.object_dimensions.append(
                            (
                                "resource",
                                CapturedValue(
                                    resource.state,
                                    resource.updated_turn_number,
                                    resource.updated_update_id,
                                    resource.updated_transition_id,
                                ),
                            )
                        )
                self.container.captured.append(
                    CapturedObject(
                        entity.entity_id,
                        entity.key,
                        entity.scene_key,
                        entity.registered_turn_number,
                        entity.registered_update_id,
                        tuple(self.container.object_dimensions),
                    )
                )
            elif entity.kind == "structure":
                self.container.structure_dimensions = []
                for dimension in entity.dimensions:
                    if (
                        dimension == "integrity"
                        and dimension in self.container.allowed_dimensions[entity.key]
                    ):
                        integrity = entity.dimensions["integrity"]
                        self.container.structure_dimensions.append(
                            (
                                "integrity",
                                CapturedValue(
                                    integrity.state,
                                    integrity.updated_turn_number,
                                    integrity.updated_update_id,
                                    integrity.updated_transition_id,
                                ),
                            )
                        )
                self.container.captured.append(
                    CapturedStructure(
                        entity.entity_id,
                        entity.key,
                        entity.scene_key,
                        entity.registered_turn_number,
                        entity.registered_update_id,
                        tuple(self.container.structure_dimensions),
                    )
                )
        self.container.entities_captured = True
        return self

    def capture_bodies(self) -> Self:
        if self.container.input is None or not self.container.entities_captured:
            raise RuntimeError("Physical bodies require captured entities")
        self.container.bodies = bodies.run(
            BodyInput(self.container.input.characters, self.container.input.scene)
        )
        return self

    def materialize(self) -> PhysicalContext:
        if (
            self.container.input is None
            or not self.container.fronts_indexed
            or not self.container.owner_selected
            or not self.container.actors_indexed
            or not self.container.entities_indexed
            or not self.container.dimensions_selected
            or not self.container.entities_captured
            or self.container.bodies is None
        ):
            raise RuntimeError("Physical capture has not completed")
        return PhysicalContext(
            self.container.input.game_revision,
            self.container.input.front_state.revision,
            self.container.input.front_id,
            self.container.owner.label if self.container.owner is not None else None,
            self.container.input.scene.location,
            tuple(self.container.captured),
            tuple(self.container.required_reads),
            tuple(self.container.actors.items()),
            frozenset(self.container.input.scene.physical_facts),
            self.container.bodies,
        )

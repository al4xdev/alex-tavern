import json
from typing import Self

from backend_logic.storage.files import JsonValue

from .container import Container
from .contracts import Input, UserScene


class Pipe:
    def __init__(self) -> None:
        self.container = Container()

    @classmethod
    def get(cls, initial: Input) -> Self:
        pipe = cls()
        pipe.container.input = initial
        return pipe

    def render_scene(self) -> Self:
        """Require empty/input; keep history.lines identity; append CURRENT SCENE and zones."""
        initial = self.container.input
        if self.container.stage != "empty" or initial is None:
            raise RuntimeError("Scene rendering requires empty stage and input")
        self.container.present_ids = tuple(
            identity
            for identity in initial.characters
            if identity in initial.scene.present_characters
        )
        lines = initial.history.lines
        self.container.lines = lines
        lines.append("CURRENT SCENE:")
        lines.append(f"  Location: {initial.scene.location}")
        lines.append(f"  Time: {initial.scene.time_of_day}")
        lines.append(
            f"  Physical facts: {json.dumps(initial.scene.physical_facts, ensure_ascii=False)}"
        )
        if initial.scene.zones:
            lines.append("  Zones (audibility is one-way as listed; same zone always perceives):")
            for zone, audible in initial.scene.zones.items():
                occupants = [
                    initial.characters[cid].mind.name
                    for cid, position in initial.scene.positions.items()
                    if position == zone and cid in initial.characters
                ]
                hears = ", ".join(audible) if audible else "nothing outside itself"
                who = ", ".join(occupants) if occupants else "nobody"
                lines.append(f"    {zone}: hears {hears} | occupants: {who}")
            unplaced = [
                initial.characters[cid].mind.name
                for cid in initial.scene.present_characters
                if cid != "Player"
                and cid in initial.characters
                and cid not in initial.scene.positions
            ]
            if unplaced:
                lines.append(f"    unplaced (perceive everything): {', '.join(unplaced)}")
        lines.append("")
        self.container.stage = "scene"
        return self

    def render_physical(self) -> Self:
        """Require scene; append CAPTURED PHYSICAL AUTHORITY when physical is present."""
        initial = self.container.input
        lines = self.container.lines
        if (
            self.container.stage != "scene"
            or initial is None
            or lines is None
            or self.container.present_ids is None
            or lines is not initial.history.lines
        ):
            raise RuntimeError("Physical rendering requires scene stage and intermediates")
        if initial.physical is not None:
            catalog: list[JsonValue] = [
                {
                    "entity_key": entity.key,
                    "kind": entity.kind,
                    "scene_key": entity.scene_key,
                    "dimensions": dict[str, JsonValue](
                        {dimension: value.state for dimension, value in entity.dimensions}
                    ),
                }
                for entity in initial.physical.entities
            ]
            payload: dict[str, JsonValue] = {
                "base_revision": initial.physical.game_revision,
                "base_front_revision": initial.physical.front_revision,
                "owner_front": initial.physical.owner_front_reference,
                "catalog": catalog,
                "required_reads": [
                    {"entity_key": key, "dimension": dim, "state": state}
                    for key, dim, state in initial.physical.required_reads
                ],
                "state_vocabularies": {
                    "vitality": ["active", "dead", "incapacitated"],
                    "aperture": ["ajar", "closed", "open"],
                    "security": ["locked", "sealed", "unlocked"],
                    "integrity": ["damaged", "destroyed", "intact"],
                    "traversability": ["clear", "obstructed"],
                    "resource": ["ready", "spent"],
                },
            }
            lines.append(
                "CAPTURED PHYSICAL AUTHORITY"
                " (only these existing entity/dimension references are available):"
            )
            lines.append(json.dumps(payload, ensure_ascii=False))
            lines.append(
                "Declare physical_proposal even for no change, with explicit empty arrays."
                " Reads and consulted_refs must name every transition source and required"
                " current-condition read. Each registration/transition must cite its exact"
                " perception_event_index: registration uses scene_change or physical_outcome;"
                " transition uses physical_outcome, never an attempt or spoken claim. New"
                " entities are explicit registrations, not inferred from prose. Registration"
                " and transition of the same entity in one resolution are invalid."
                " Program-owned provenance is not model-authored."
            )
            lines.append("")
        self.container.stage = "physical"
        return self

    def render_moods(self) -> Self:
        """Require physical; append CURRENT MOODS for global present or captured local actors."""
        initial = self.container.input
        lines = self.container.lines
        present_ids = self.container.present_ids
        if (
            self.container.stage != "physical"
            or initial is None
            or lines is None
            or present_ids is None
            or lines is not initial.history.lines
        ):
            raise RuntimeError("Mood rendering requires physical stage and intermediates")
        lines.append("CURRENT MOODS:")
        if initial.local_actors is None:
            for cid in present_ids:
                lines.append(
                    f"  NAME={initial.references.public(cid)}"
                    f" | Mood: {initial.characters[cid].mind.current_mood}"
                )
        else:
            for actor in initial.local_actors:
                lines.append(
                    f"  NAME={initial.references.public(actor.actor_id)} | Mood: {actor.mood}"
                )
        lines.append("")
        self.container.stage = "moods"
        return self

    def materialize(self) -> UserScene:
        if (
            self.container.stage != "moods"
            or self.container.input is None
            or self.container.lines is None
            or self.container.lines is not self.container.input.history.lines
        ):
            raise RuntimeError("User scene has not completed")
        return UserScene(self.container.lines)

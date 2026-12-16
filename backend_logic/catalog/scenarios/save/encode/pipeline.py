"""Serialize owner-authored setup, not resolved session state or model context."""

from typing import Self

from backend_logic.catalog.characters.contracts import CharacterDefinition
from backend_logic.storage.files import JsonValue

from ...contracts import PhysicalEntityDefinition, ScenarioDefinition, SceneDefinition
from .container import Container
from .contracts import Output


class Pipe:
    def __init__(self) -> None:
        self.container = Container()

    @classmethod
    def get(cls, initial: ScenarioDefinition) -> Self:
        pipe = cls()
        pipe.container.input = initial
        return pipe

    def encode_authored_fields(self, *, omit_none: bool) -> Self:
        """Require input; set document using the authoring contract without resolving presets."""
        initial = self.container.input
        if initial is None:
            raise RuntimeError("encode_authored_fields requires input")
        document: dict[str, JsonValue] = {
            "controlled_character_id": initial.controlled_character_id,
            "characters": (
                {key: _encode_character(character) for key, character in initial.characters.items()}
                if initial.characters is not None
                else None
            ),
            "scene": _encode_scene(initial.scene) if initial.scene is not None else None,
            "narrator_directives": initial.narrator_directives,
            "scenario_name": initial.scenario_name,
            "character_preset_ids": dict[str, JsonValue](initial.character_preset_ids),
            "physical_entities": (
                [
                    _encode_entity(entity, omit_none=omit_none)
                    for entity in initial.physical_entities
                ]
                if initial.physical_entities is not None
                else None
            ),
        }
        self.container.document = (
            {key: value for key, value in document.items() if value is not None}
            if omit_none
            else document
        )
        return self

    def materialize(self) -> Output:
        """Require document; return serialization data only, without writing a file."""
        if self.container.document is None:
            raise RuntimeError("materialize requires document")
        return Output(self.container.document)


def _encode_character(character: CharacterDefinition) -> dict[str, JsonValue]:
    return {
        "mind": {
            "name": character.mind.name,
            "personality": character.mind.personality,
            "knowledge": list[JsonValue](character.mind.knowledge),
            "current_mood": character.mind.current_mood,
        },
        "body": {
            "name": character.body.name,
            "physical_description": character.body.physical_description,
            "outfit": character.body.outfit,
        },
    }


def _encode_scene(scene: SceneDefinition) -> dict[str, JsonValue]:
    document: dict[str, JsonValue] = {
        "location": scene.location,
        "time_of_day": scene.time_of_day,
        "present_characters": list[JsonValue](scene.present_characters),
        "physical_facts": dict[str, JsonValue](scene.physical_facts),
    }
    # An unauthored zone graph stays absent from the document (see SceneDefinition).
    if scene.zones is not None:
        document["zones"] = {key: list[JsonValue](n) for key, n in scene.zones.items()}
    if scene.positions is not None:
        document["positions"] = dict[str, JsonValue](scene.positions)
    return document


def _encode_entity(entity: PhysicalEntityDefinition, *, omit_none: bool) -> dict[str, JsonValue]:
    document: dict[str, JsonValue] = {
        "entity_id": entity.entity_id,
        "key": entity.key,
        "kind": entity.kind,
    }
    # Pydantic exclude_none applies inside nested models, not just at the root.
    if entity.scene_key is not None or not omit_none:
        document["scene_key"] = entity.scene_key
    document["dimensions"] = dict[str, JsonValue](entity.dimensions.items())
    return document

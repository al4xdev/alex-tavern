"""Decode authored fields without resolving presets or materializing session state."""

from typing import Self

from backend_logic.catalog.characters.contracts import (
    BodyDefinition,
    CharacterDefinition,
    MindDefinition,
)
from backend_logic.storage.files import JsonValue
from backend_logic.world.physical.contracts import PhysicalDimension, PhysicalKind

from ..contracts import PhysicalEntityDefinition, ScenarioDefinition, SceneDefinition
from .container import Container
from .contracts import Input, Output


def _object(value: JsonValue) -> dict[str, JsonValue]:
    if not isinstance(value, dict):
        raise ValueError("Scenario authored field requires an object")
    return value


def _string(value: JsonValue) -> str:
    if not isinstance(value, str):
        raise ValueError("Scenario authored field requires a string")
    return value


def _optional_string(value: JsonValue) -> str | None:
    return None if value is None else _string(value)


def _strings(value: JsonValue) -> list[str]:
    if not isinstance(value, list):
        raise ValueError("Scenario authored field requires a string array")
    return [_string(item) for item in value]


def _string_map(value: JsonValue) -> dict[str, str]:
    return {key: _string(item) for key, item in _object(value).items()}


def _character(value: JsonValue) -> CharacterDefinition:
    fields = _object(value)
    mind = _object(fields.get("mind"))
    body = _object(fields.get("body"))
    return CharacterDefinition(
        mind=MindDefinition(
            name=_string(mind.get("name")),
            personality=_string(mind.get("personality", "")),
            knowledge=_strings(mind.get("knowledge", [])),
            current_mood=_string(mind.get("current_mood", "")),
        ),
        body=BodyDefinition(
            name=_string(body.get("name")),
            physical_description=_string(body.get("physical_description", "")),
            outfit=_string(body.get("outfit", "")),
        ),
    )


def _characters(value: JsonValue) -> dict[str, CharacterDefinition] | None:
    if value is None:
        return None
    return {key: _character(item) for key, item in _object(value).items()}


def _scene(value: JsonValue) -> SceneDefinition | None:
    if value is None:
        return None
    fields = _object(value)
    return SceneDefinition(
        location=_string(fields.get("location", "")),
        time_of_day=_string(fields.get("time_of_day", "")),
        present_characters=_strings(fields.get("present_characters", [])),
        physical_facts=_string_map(fields.get("physical_facts", {})),
        zones=(
            None
            if "zones" not in fields
            else {key: _strings(item) for key, item in _object(fields["zones"]).items()}
        ),
        positions=None if "positions" not in fields else _string_map(fields["positions"]),
    )


def _physical_kind(value: JsonValue) -> PhysicalKind:
    match value:
        case "actor" | "passage" | "container" | "object" | "structure":
            return value
        case _:
            raise ValueError("Scenario physical entity requires a known kind")


def _physical_dimension(value: str) -> PhysicalDimension:
    match value:
        case "vitality" | "aperture" | "security" | "integrity" | "traversability" | "resource":
            return value
        case _:
            raise ValueError("Scenario physical entity requires a known dimension")


def _physical_entities(value: JsonValue) -> list[PhysicalEntityDefinition] | None:
    if value is None:
        return None
    if not isinstance(value, list):
        raise ValueError("Scenario physical entities require an array")
    entities: list[PhysicalEntityDefinition] = []
    for item in value:
        fields = _object(item)
        # PhysicalEntityInput alone forbids extras; provenance cannot become authored state.
        for key in fields:
            if key not in ("entity_id", "key", "kind", "scene_key", "dimensions"):
                raise ValueError("Scenario physical entity contains an unknown field")
        entities.append(
            PhysicalEntityDefinition(
                entity_id=_string(fields.get("entity_id")),
                key=_string(fields.get("key")),
                kind=_physical_kind(fields.get("kind")),
                scene_key=_optional_string(fields.get("scene_key")),
                dimensions={
                    _physical_dimension(key): _string(state)
                    for key, state in _object(fields.get("dimensions")).items()
                },
            )
        )
    return entities


class Pipe:
    def __init__(self) -> None:
        self.container = Container()

    @classmethod
    def get(cls, initial: Input) -> Self:
        pipe = cls()
        pipe.container.input = initial
        return pipe

    def require_object(self) -> Self:
        """Read input.document; require an object and set object_fields. No coercion or I/O."""
        if self.container.input is None:
            raise RuntimeError("Scenario decoding requires input")
        self.container.object_fields = _object(self.container.input.document)
        return self

    def decode_authored_fields(self) -> Self:
        """Require object_fields; set definition with authored omissions, not session defaults."""
        fields = self.container.object_fields
        if fields is None:
            raise RuntimeError("Scenario decoding requires object fields")
        # Construct only after all fields validate: no partially admitted definition escapes.
        # Physical state legality and reference resolution belong to session admission.
        self.container.definition = ScenarioDefinition(
            controlled_character_id=_optional_string(fields.get("controlled_character_id")),
            characters=_characters(fields.get("characters")),
            scene=_scene(fields.get("scene")),
            narrator_directives=_optional_string(fields.get("narrator_directives")),
            scenario_name=_optional_string(fields.get("scenario_name")),
            character_preset_ids=_string_map(fields.get("character_preset_ids", {})),
            physical_entities=_physical_entities(fields.get("physical_entities")),
        )
        return self

    def materialize(self) -> Output:
        """Require definition; return a typed authoring document, never a model prompt."""
        if self.container.definition is None:
            raise RuntimeError("Scenario decoding requires a definition")
        return Output(definition=self.container.definition)

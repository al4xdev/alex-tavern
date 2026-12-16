"""Characters (Source models.py 82-113, dict_to_character 540-559) and control ownership.

Divergence: the Source applied `str()` to `personality` and `list()` to `knowledge` and
ignored extra keys in `mind`/`body` (S20 case 5h). D admits exact strings only.
"""

from backend_logic.storage.files import JsonValue
from backend_logic.storage.wire import Fields, obj
from backend_logic.world.characters.contracts import ActorId, Body, Character, Mind

from ..contracts import ControlOwnership
from . import Wire

MIND = ("name", "personality", "knowledge", "current_mood")
BODY = ("name", "physical_description", "outfit")


def decode_body(value: JsonValue, path: str) -> Body:
    fields = Fields(value, path, BODY)
    return Body(
        fields.string("name"), fields.string("physical_description"), fields.string("outfit")
    )


def encode_body(value: Body) -> Wire:
    return {
        "name": value.name,
        "physical_description": value.physical_description,
        "outfit": value.outfit,
    }


def decode_character(value: JsonValue, path: str) -> Character:
    fields = Fields(value, path, ("mind", "body"))
    mind = Fields(fields.value("mind"), fields.at("mind"), MIND)
    return Character(
        Mind(
            mind.string("name"),
            mind.string("personality"),
            mind.strings("knowledge"),
            mind.string("current_mood"),
        ),
        decode_body(fields.value("body"), fields.at("body")),
    )


def encode_character(value: Character) -> Wire:
    return {
        "mind": {
            "name": value.mind.name,
            "personality": value.mind.personality,
            "knowledge": list(value.mind.knowledge),
            "current_mood": value.mind.current_mood,
        },
        "body": encode_body(value.body),
    }


def decode_characters(value: JsonValue, path: str) -> dict[ActorId, Character]:
    # Insertion order is the canonical cast order (scene presence is checked against it).
    return {
        ActorId(key): decode_character(item, f"{path}.{key}")
        for key, item in obj(value, path).items()
    }


def encode_characters(value: dict[ActorId, Character]) -> Wire:
    return {key: encode_character(item) for key, item in value.items()}


def decode_control(value: JsonValue, path: str) -> ControlOwnership:
    fields = Fields(value, path, ("controlled_character_id",))
    return ControlOwnership(ActorId(fields.string("controlled_character_id")))


def encode_control(value: ControlOwnership) -> Wire:
    return {"controlled_character_id": value.controlled_character_id}

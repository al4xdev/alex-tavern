"""Scene (Source models.py 116-130). Presence order/uniqueness/sentinel is admission, not shape."""

from typing import Literal

from backend_logic.storage.files import JsonValue
from backend_logic.storage.wire import Fields, obj, string, strings
from backend_logic.world.characters.contracts import ActorId
from backend_logic.world.scene.contracts import Scene

from . import Wire

SCENE = ("location", "time_of_day", "present_characters", "physical_facts", "zones", "positions")


def _presence(value: str) -> ActorId | Literal["Player"]:
    # The program-only control sentinel stays a distinct literal, never an ActorId.
    return "Player" if value == "Player" else ActorId(value)


def decode_scene(value: JsonValue, path: str) -> Scene:
    fields = Fields(value, path, SCENE)
    zones = fields.obj("zones")
    return Scene(
        fields.string("location"),
        fields.string("time_of_day"),
        [_presence(item) for item in fields.strings("present_characters")],
        fields.string_map("physical_facts"),
        {key: strings(item, f"{fields.at('zones')}.{key}") for key, item in zones.items()},
        {
            ActorId(key): string(item, f"{fields.at('positions')}.{key}")
            for key, item in obj(fields.value("positions"), fields.at("positions")).items()
        },
    )


def encode_scene(value: Scene) -> Wire:
    return {
        "location": value.location,
        "time_of_day": value.time_of_day,
        "present_characters": list(value.present_characters),
        "physical_facts": dict(value.physical_facts),
        "zones": {key: list(item) for key, item in value.zones.items()},
        # str(): the ActorId key widened to the JSON key type (dict is invariant).
        "positions": {str(key): zone for key, zone in value.positions.items()},
    }

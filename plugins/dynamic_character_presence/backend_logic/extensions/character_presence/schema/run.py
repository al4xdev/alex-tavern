from backend_logic.storage.files import JsonValue
from backend_logic.world.characters.contracts import ActorId

from ..contracts import Roster


def _names(entries: tuple[tuple[ActorId, str], ...]) -> dict[str, JsonValue]:
    names: list[JsonValue] = [name for _, name in entries]
    if not names:
        # Nobody can take this direction: an empty array is the only admissible value.
        return {"type": "array", "items": {"type": "string"}, "maxItems": 0}
    return {"type": "array", "items": {"type": "string", "enum": names}}


def run(initial: Roster) -> dict[str, JsonValue]:
    """Closed, nullable; arrivals enumerate absent names, departures present names."""
    return {
        "type": ["object", "null"],
        "properties": {
            "arrivals": _names(initial.absent),
            "departures": _names(initial.present),
        },
        "required": ["arrivals", "departures"],
        "additionalProperties": False,
        "description": (
            "Who arrives in or leaves the scene during this beat, by name. "
            "Null when presence does not change."
        ),
    }

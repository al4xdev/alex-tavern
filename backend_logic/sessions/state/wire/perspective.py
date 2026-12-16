"""Perspectives and dispositions (Source models.py 133-178, 562-584).

Divergence: the Source rebuilt disposition scalars with `float()` (S20 case 5g: a string
"0.5" was accepted). D requires JSON floats; the encoder always writes floats.
"""

from backend_logic.storage.files import JsonValue
from backend_logic.storage.wire import Fields, obj
from backend_logic.world.characters.contracts import ActorId
from backend_logic.world.characters.disposition import Disposition, Dispositions
from backend_logic.world.characters.perspective import PersonView, Perspective

from . import Wire

PERSON = ("known_name", "reference", "source_turn")
PERSPECTIVE = (
    "initialized_turn",
    "processed_through_turn",
    "people",
    "recent_memory",
    "memory_summary",
    "memory_through_turn",
)
DISPOSITION = ("baseline", "value", "gravity")


def decode_perspective(value: JsonValue, path: str) -> Perspective:
    fields = Fields(value, path, PERSPECTIVE)
    people: dict[ActorId, PersonView] = {}
    for key, item in fields.obj("people").items():
        person = Fields(item, f"{fields.at('people')}.{key}", PERSON)
        people[ActorId(key)] = PersonView(
            person.optional_string("known_name"),
            person.string("reference"),
            person.integer("source_turn"),
        )
    return Perspective(
        fields.integer("initialized_turn"),
        fields.integer("processed_through_turn"),
        people,
        fields.strings("recent_memory"),
        fields.string("memory_summary"),
        fields.integer("memory_through_turn"),
    )


def encode_perspective(value: Perspective) -> Wire:
    return {
        "initialized_turn": value.initialized_turn,
        "processed_through_turn": value.processed_through_turn,
        "people": {
            key: {
                "known_name": item.known_name,
                "reference": item.reference,
                "source_turn": item.source_turn,
            }
            for key, item in value.people.items()
        },
        "recent_memory": list(value.recent_memory),
        "memory_summary": value.memory_summary,
        "memory_through_turn": value.memory_through_turn,
    }


def decode_perspectives(value: JsonValue, path: str) -> dict[ActorId, Perspective]:
    return {
        ActorId(key): decode_perspective(item, f"{path}.{key}")
        for key, item in obj(value, path).items()
    }


def encode_perspectives(value: dict[ActorId, Perspective]) -> Wire:
    return {key: encode_perspective(item) for key, item in value.items()}


def decode_dispositions(value: JsonValue, path: str) -> Dispositions:
    fields = Fields(value, path, ("per_dyad",))
    per_dyad: dict[ActorId, dict[ActorId, dict[str, Disposition]]] = {}
    for observer, targets in fields.obj("per_dyad").items():
        observer_path = f"{fields.at('per_dyad')}.{observer}"
        per_target: dict[ActorId, dict[str, Disposition]] = {}
        for target, axes in obj(targets, observer_path).items():
            target_path = f"{observer_path}.{target}"
            per_axis: dict[str, Disposition] = {}
            for axis, scalars in obj(axes, target_path).items():
                item = Fields(scalars, f"{target_path}.{axis}", DISPOSITION)
                per_axis[axis] = Disposition(
                    item.real("baseline"), item.real("value"), item.real("gravity")
                )
            per_target[ActorId(target)] = per_axis
        per_dyad[ActorId(observer)] = per_target
    return Dispositions(per_dyad)


def encode_dispositions(value: Dispositions) -> Wire:
    return {
        "per_dyad": {
            observer: {
                target: {
                    axis: {
                        "baseline": float(item.baseline),
                        "value": float(item.value),
                        "gravity": float(item.gravity),
                    }
                    for axis, item in axes.items()
                }
                for target, axes in targets.items()
            }
            for observer, targets in value.per_dyad.items()
        }
    }

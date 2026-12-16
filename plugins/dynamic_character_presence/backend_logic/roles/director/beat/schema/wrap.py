"""dev.alex-tavern.dynamic-character-presence: wraps
`backend_logic.roles.director.beat.schema.run`.

Adds the required, nullable `presence_update` property when the beat's context wrapper
captured a roster (turn, setting on). The roster must describe exactly the present names
the core schema was given; anything else is a broken handoff and fails the beat.
"""

from typing import Protocol

from backend_logic.extensions.character_presence import slots
from backend_logic.extensions.character_presence.contracts import FIELD
from backend_logic.extensions.character_presence.schema import run as describing_schema
from backend_logic.extensions.scope import current_or_none

from backend_logic.storage.files import JsonValue

from .contracts import Input


class Run(Protocol):
    def __call__(self, initial: Input) -> dict[str, JsonValue]: ...


def wrap(original_run: Run) -> Run:
    def run(initial: Input) -> dict[str, JsonValue]:
        document = original_run(initial)
        scope = current_or_none()
        if scope is None or scope.kind != "turn" or not slots.roster.is_set():
            return document
        roster = slots.roster.get()
        if tuple(name for _, name in roster.present) != initial.present_public_names:
            raise RuntimeError("presence roster does not match the beat's present names")
        properties, required = document["properties"], document["required"]
        if not isinstance(properties, dict) or not isinstance(required, list):
            raise RuntimeError("core Director schema lost its properties or required list")
        properties[FIELD] = describing_schema.run(roster)
        required.append(FIELD)
        return document

    return run

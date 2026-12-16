from dataclasses import dataclass

from backend_logic.storage.files import JsonValue

from ..contracts import Roster


@dataclass(frozen=True, repr=False)
class Input:
    """`value` passed structured admission against `schema.run(roster)` but is still model
    output; `roster` is the one that schema was built from (same beat)."""

    value: JsonValue
    roster: Roster

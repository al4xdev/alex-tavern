from dataclasses import dataclass
from typing import Literal

from ..characters.contracts import ActorId


@dataclass(repr=False)
class Scene:
    location: str
    time_of_day: str
    # Source control sentinel remains PROGRAM-ONLY. Never serialize this as a prompt.
    # Admission checks canonical actor order, uniqueness and the final sentinel.
    present_characters: list[ActorId | Literal["Player"]]
    physical_facts: dict[str, str]
    zones: dict[str, list[str]]
    positions: dict[ActorId, str]

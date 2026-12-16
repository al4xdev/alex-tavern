from dataclasses import dataclass
from typing import Literal

from backend_logic.world.characters.contracts import ActorId

from .contracts import Input


@dataclass
class Container:
    input: Input | None = None
    present_ids: tuple[ActorId, ...] | None = None
    lines: list[str] | None = None
    stage: Literal["empty", "scene", "physical", "moods"] = "empty"

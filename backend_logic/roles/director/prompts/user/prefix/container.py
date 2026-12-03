from dataclasses import dataclass
from typing import Literal

from backend_logic.roles.director.local.capture.contracts import CapturedActor
from backend_logic.world.characters.contracts import ActorId

from .contracts import Input


@dataclass
class Container:
    input: Input | None = None
    present_ids: tuple[ActorId, ...] | None = None
    absent_ids: tuple[ActorId, ...] | None = None
    local_actor_map: dict[ActorId, CapturedActor] | None = None
    lines: list[str] | None = None
    stage: Literal["empty", "selected", "present", "absent", "summary"] = "empty"

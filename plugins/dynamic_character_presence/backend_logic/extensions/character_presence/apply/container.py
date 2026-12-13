from dataclasses import dataclass

from backend_logic.world.characters.contracts import ActorId
from backend_logic.world.scene.presence.contracts import Presence

from ..contracts import Applied, Rejected
from .contracts import Input


@dataclass(repr=False)
class Container:
    input: Input | None = None
    requested: list[str] | None = None
    admitted: Presence | None = None
    present: tuple[ActorId, ...] | None = None
    output: Applied | Rejected | None = None

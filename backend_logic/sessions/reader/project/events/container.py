from dataclasses import dataclass

from backend_logic.world.fronts.contracts import FrontEvent

from ..contracts import EventProjection
from .contracts import Input


@dataclass
class Container:
    input: Input | None = None
    witnessed: list[FrontEvent] | None = None
    output: EventProjection | None = None

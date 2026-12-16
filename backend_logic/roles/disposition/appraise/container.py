from dataclasses import dataclass, field
from typing import Literal

from .contracts import Input, RelationshipDelta

type Stage = Literal["empty", "appraised", "integrated"]


@dataclass(repr=False)
class Container:
    input: Input | None = None
    deltas: tuple[RelationshipDelta, ...] = field(default_factory=tuple)
    ran: bool = False
    stage: Stage = "empty"

from dataclasses import dataclass
from typing import Literal

from ..contracts import DurableState, PhysicalEntity
from .contracts import Input

type Stage = Literal["empty", "built", "admitted"]


@dataclass(repr=False)
class Container:
    input: Input | None = None
    entities: list[PhysicalEntity] | None = None
    world: DurableState | None = None
    stage: Stage = "empty"

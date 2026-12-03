from dataclasses import dataclass
from typing import Literal

from ..contracts import DurableState
from .contracts import Input

type Stage = Literal["empty", "applied", "admitted"]


@dataclass(repr=False)
class Container:
    input: Input | None = None
    world: DurableState | None = None
    stage: Stage = "empty"

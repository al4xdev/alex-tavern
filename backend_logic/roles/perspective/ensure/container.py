from dataclasses import dataclass
from typing import Literal

from backend_logic.world.characters.perspective import Perspective

from .contracts import Input

type Stage = Literal["empty", "initialized", "updated", "captured", "revised"]


@dataclass(repr=False)
class Container:
    input: Input | None = None
    perspective: Perspective | None = None
    initialized: bool = False
    identity_updated: bool = False
    memory_revised: bool = False
    stage: Stage = "empty"

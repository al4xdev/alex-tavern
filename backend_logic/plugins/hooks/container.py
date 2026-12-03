from dataclasses import dataclass
from typing import Literal

from .contracts import Input

type Stage = Literal["empty", "ready"]


@dataclass(repr=False)
class Container:
    input: Input | None = None
    stage: Stage = "empty"

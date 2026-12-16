from dataclasses import dataclass
from typing import Literal

from ..history import InputRecord
from .contracts import Input

type Stage = Literal["empty", "sliced"]


@dataclass(repr=False)
class Container:
    input: Input | None = None
    output: list[InputRecord] | None = None
    stage: Stage = "empty"

from dataclasses import dataclass
from typing import Literal

from .contracts import Input

type Stage = Literal["empty", "removed"]


@dataclass(repr=False)
class Container:
    input: Input | None = None
    deleted: bool | None = None
    stage: Stage = "empty"

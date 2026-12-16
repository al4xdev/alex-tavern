from dataclasses import dataclass
from typing import Literal

from .contracts import Input

type Stage = Literal["empty", "scanned"]


@dataclass(repr=False)
class Container:
    input: Input | None = None
    hits: list[str] | None = None
    stage: Stage = "empty"

from dataclasses import dataclass
from typing import Literal

from .contracts import Input, Output

type Stage = Literal["empty", "resolved"]


@dataclass(repr=False)
class Container:
    input: Input | None = None
    output: Output | None = None
    stage: Stage = "empty"

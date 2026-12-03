from dataclasses import dataclass
from typing import Literal

from .contracts import Input


@dataclass(repr=False)
class Container:
    input: Input | None = None
    stage: Literal["empty", "world", "fronts", "presence", "history"] = "empty"

from dataclasses import dataclass
from typing import Literal

from .contracts import Input, Output


@dataclass
class Container:
    input: Input | None = None
    keep_recent: int | None = None
    adapted: bool | None = None
    output: Output | None = None
    stage: Literal["empty", "windowed", "partitioned"] = "empty"

from dataclasses import dataclass
from typing import Literal

from .contracts import Hashes, Input, Output


@dataclass
class Container:
    stage: Literal["empty", "confirmed", "hashed", "bound"] = "empty"
    input: Input | None = None
    hashes: Hashes | None = None
    output: Output | None = None

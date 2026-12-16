from dataclasses import dataclass
from typing import Literal

from ..assess.contracts import Disabled, Measured
from .contracts import Input, Output


@dataclass
class Container:
    input: Input | None = None
    assessed: Disabled | Measured | None = None
    output: Output | None = None
    stage: Literal["empty", "policy", "assessed", "decided"] = "empty"

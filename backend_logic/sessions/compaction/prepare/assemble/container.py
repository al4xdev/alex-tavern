from dataclasses import dataclass
from typing import Literal

from ...checkpoint.contracts import PluginDelta
from .contracts import Hashes, Input, Output


@dataclass
class Container:
    stage: Literal["empty", "confirmed", "diffed", "hashed", "bound"] = "empty"
    input: Input | None = None
    deltas: list[PluginDelta] | None = None
    hashes: Hashes | None = None
    output: Output | None = None

from dataclasses import dataclass

from .contracts import Input, Output


@dataclass
class Container:
    input: Input | None = None
    indices: tuple[int, ...] | None = None
    output: Output | None = None

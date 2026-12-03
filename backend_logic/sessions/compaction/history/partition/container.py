from dataclasses import dataclass

from .contracts import Input, Output


@dataclass(repr=False)
class Container:
    input: Input | None = None
    output: Output | None = None

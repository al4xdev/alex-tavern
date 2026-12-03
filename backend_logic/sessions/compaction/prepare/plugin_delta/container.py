from dataclasses import dataclass

from .contracts import Input, Output


@dataclass
class Container:
    input: Input | None = None
    confirmed: bool = False
    output: Output | None = None

from dataclasses import dataclass

from .contracts import Input


@dataclass(repr=False)
class Container:
    input: Input | None = None
    audible: bool | None = None

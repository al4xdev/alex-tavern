from dataclasses import dataclass

from .contracts import Input


@dataclass
class Container:
    input: Input | None = None
    checked: bool = False

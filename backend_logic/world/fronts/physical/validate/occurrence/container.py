from dataclasses import dataclass

from .contracts import Input


@dataclass
class Container:
    input: Input | None = None
    occurrence_checked: bool = False
    bindings_checked: bool = False

from dataclasses import dataclass

from .contracts import Input


@dataclass
class Container:
    input: Input | None = None
    occurrences_checked: bool = False
    conditions_checked: bool = False

from dataclasses import dataclass

from .contracts import Input


@dataclass
class Container:
    input: Input | None = None
    entities_checked: bool = False
    keys_checked: bool = False
    actors_checked: bool = False

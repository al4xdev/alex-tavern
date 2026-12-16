from dataclasses import dataclass

from ....contracts import FrontEvent


@dataclass
class Container:
    input: FrontEvent | None = None
    checked: bool = False

from dataclasses import dataclass

from ...contracts import FrontEvent
from .contracts import Input


@dataclass
class Container:
    input: Input | None = None
    ordered: list[FrontEvent] | None = None
    output: list[FrontEvent] | None = None

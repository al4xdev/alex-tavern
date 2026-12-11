from dataclasses import dataclass, field

from ..contracts import Command
from .contracts import Rejection


@dataclass
class Container:
    collected: tuple[Command, ...] | None = None
    admitted: list[Command] = field(default_factory=list)
    rejected: list[Rejection] = field(default_factory=list)
    admission_done: bool = False

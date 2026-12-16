from dataclasses import dataclass, field
from typing import Literal

from .contracts import Input

type Stage = Literal["empty", "audited"]


@dataclass(repr=False)
class Container:
    input: Input | None = None
    categories: tuple[str, ...] = field(default_factory=tuple)
    ran: bool = False
    stage: Stage = "empty"

from dataclasses import dataclass
from typing import Literal

from .contracts import Input

type Stage = Literal["empty", "planned"]


@dataclass(repr=False)
class Container:
    input: Input | None = None
    due_event: str | None = None
    ran: bool = False
    stage: Stage = "empty"

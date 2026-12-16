from dataclasses import dataclass
from typing import Literal

from .contracts import ImpulseKey, Input

type Stage = Literal["empty", "checked", "derived"]


@dataclass(repr=False)
class Container:
    input: Input | None = None
    objective: str | None = None
    key: ImpulseKey = "none"
    rendered: str = ""
    stage: Stage = "empty"

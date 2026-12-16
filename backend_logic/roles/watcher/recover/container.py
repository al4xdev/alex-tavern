from dataclasses import dataclass
from typing import Literal

from .contracts import Input, RecoveryRung

type Stage = Literal["empty", "selected", "recovered"]


@dataclass(repr=False)
class Container:
    input: Input | None = None
    rung: RecoveryRung = "none"
    event_now: str | None = None
    stage: Stage = "empty"

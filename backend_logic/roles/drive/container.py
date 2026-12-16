from dataclasses import dataclass
from typing import Literal

from .contracts import DriveDecision, Input

type Stage = Literal["empty", "evaluated", "seeded"]


@dataclass(repr=False)
class Container:
    input: Input | None = None
    decision: DriveDecision | None = None
    event_seed: str = ""
    stage: Stage = "empty"

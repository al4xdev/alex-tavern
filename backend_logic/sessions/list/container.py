from dataclasses import dataclass
from typing import Literal

from .contracts import Input, SessionSummary

type Stage = Literal["empty", "scanned", "sorted"]


@dataclass(repr=False)
class Container:
    input: Input | None = None
    summaries: list[SessionSummary] | None = None
    stage: Stage = "empty"

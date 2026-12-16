from dataclasses import dataclass
from typing import Literal

from ..contracts import RetainablePayload
from .contracts import Input

type Stage = Literal["empty", "identified", "presented"]


@dataclass(repr=False)
class Container:
    input: Input | None = None
    operation_id: str | None = None
    output: RetainablePayload | None = None
    stage: Stage = "empty"

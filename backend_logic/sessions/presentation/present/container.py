from dataclasses import dataclass
from typing import Literal

from backend_logic.presentation.contracts import OutputTexts

from ..contracts import RetainablePayload
from .contracts import Input

type Stage = Literal["empty", "identified", "selected", "transformed", "rendered"]


@dataclass(repr=False)
class Container:
    input: Input | None = None
    operation_id: str | None = None
    selected: OutputTexts | None = None
    transformed: OutputTexts | None = None
    output: RetainablePayload | None = None
    stage: Stage = "empty"

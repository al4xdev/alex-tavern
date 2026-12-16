from dataclasses import dataclass
from typing import Literal

from backend_logic.llm.call.contracts import Output as CallOutput
from backend_logic.runtime.model.contracts import Input as ModelInput

from .contracts import Input, OpeningCandidate

type Stage = Literal["empty", "request", "called", "read", "formatted"]


@dataclass(repr=False)
class Container:
    input: Input | None = None
    request: ModelInput | None = None
    output: CallOutput | None = None
    candidates: list[OpeningCandidate] | None = None
    formatted: list[str] | None = None
    stage: Stage = "empty"

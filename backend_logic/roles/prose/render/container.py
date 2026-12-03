from dataclasses import dataclass
from typing import Literal

from backend_logic.llm.call.contracts import Output as CallOutput
from backend_logic.runtime.model.contracts import Input as ModelInput
from backend_logic.sessions.state.history import HistoryRecord

from .contracts import Input

type Stage = Literal["empty", "request", "called", "normalized"]


@dataclass(repr=False)
class Container:
    input: Input | None = None
    visible_history: list[HistoryRecord] | None = None
    request: ModelInput | None = None
    output: CallOutput | None = None
    narration: str | None = None
    stage: Stage = "empty"

from dataclasses import dataclass
from typing import Literal

from backend_logic.llm.call.contracts import Output as CallOutput
from backend_logic.runtime.model.contracts import Input as ModelInput

from .contracts import Input


@dataclass
class Container:
    stage: Literal["empty", "request", "unchanged", "called", "read", "normalized", "notified"] = (
        "empty"
    )
    input: Input | None = None
    public_events: int | None = None
    request: ModelInput | None = None
    output: CallOutput | None = None
    summary: str | None = None

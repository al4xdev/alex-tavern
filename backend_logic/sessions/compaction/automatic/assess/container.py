from dataclasses import dataclass

from backend_logic.llm.estimate.contracts import PromptEstimate
from backend_logic.llm.request.contracts import Message

from .contracts import Input, Output


@dataclass
class Container:
    input: Input | None = None
    enabled: bool | None = None
    messages: tuple[Message, ...] | None = None
    estimate: PromptEstimate | None = None
    output: Output | None = None

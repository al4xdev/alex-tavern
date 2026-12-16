from dataclasses import dataclass, field
from typing import Literal

from backend_logic.llm.request.contracts import Message

from .contracts import Input, SuggestedMove

type Stage = Literal["empty", "built", "suggested"]


@dataclass(repr=False)
class Container:
    input: Input | None = None
    messages: tuple[Message, ...] = field(default_factory=tuple)
    suggestions: list[SuggestedMove] = field(default_factory=list)
    stage: Stage = "empty"

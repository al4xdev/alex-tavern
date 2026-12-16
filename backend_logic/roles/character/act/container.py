from dataclasses import dataclass, field
from typing import Literal

from backend_logic.llm.request.contracts import Message

from .contracts import CharacterOutput, Input

type Stage = Literal["empty", "built", "acted"]


@dataclass(repr=False)
class Container:
    input: Input | None = None
    messages: tuple[Message, ...] = field(default_factory=tuple)
    output: CharacterOutput | None = None
    stage: Stage = "empty"

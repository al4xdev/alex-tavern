from dataclasses import dataclass, field

from ...contracts import PromptMessage


@dataclass(frozen=True, repr=False)
class Input:
    messages: tuple[PromptMessage, ...] = field(repr=False)
    instruction: str = field(repr=False)

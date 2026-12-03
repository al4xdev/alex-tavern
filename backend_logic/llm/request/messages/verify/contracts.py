from dataclasses import dataclass, field

from backend_logic.storage.files import JsonValue

from ...contracts import PromptMessage


@dataclass(frozen=True, repr=False)
class Input:
    messages: tuple[PromptMessage, ...] = field(repr=False)
    wire: JsonValue = field(repr=False)

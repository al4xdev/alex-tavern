from dataclasses import dataclass

from backend_logic.storage.files import JsonValue

from ...contracts import MessageDocument, PromptMessage


@dataclass
class Container:
    input: JsonValue = None
    received: bool = False
    documents: tuple[MessageDocument, ...] | None = None
    messages: tuple[PromptMessage, ...] | None = None

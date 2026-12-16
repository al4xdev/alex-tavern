from dataclasses import dataclass

from ...contracts import MessageDocument, PromptMessage


@dataclass
class Container:
    input: tuple[PromptMessage, ...] | None = None
    documents: tuple[MessageDocument, ...] | None = None

from dataclasses import dataclass

from ...contracts import MessageDocument, PromptMessage
from .contracts import Input


@dataclass
class Container:
    input: Input | None = None
    documents: list[MessageDocument] | None = None
    applied: bool = False
    messages: tuple[PromptMessage, ...] | None = None

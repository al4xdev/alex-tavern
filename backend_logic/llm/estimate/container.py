from dataclasses import dataclass

from ..request.contracts import PromptMessage
from .contracts import CharacterCount, EstimatedTokens


@dataclass
class Container:
    messages: tuple[PromptMessage, ...] | None = None
    characters: CharacterCount | None = None
    tokens: EstimatedTokens | None = None

from typing import Self

from ..request.contracts import PromptMessage
from ..request.messages.encode.run import run as encode_messages
from .container import Container
from .contracts import CharacterCount, EstimatedTokens, PromptEstimate


class Pipe:
    def __init__(self) -> None:
        self.container = Container()

    @classmethod
    def get(cls, initial: tuple[PromptMessage, ...]) -> Self:
        pipe = cls()
        pipe.container.messages = tuple(initial)
        return pipe

    def measure(self) -> Self:
        """Source sum len(str(content)): missing='', null='None', containers use Python repr.

        This does NOT stringify the wire content. Count Unicode codepoints, not UTF8
        bytes or JSON serialization length. No role/extension/schema/template overhead.
        """
        messages = self.container.messages
        if messages is None:
            raise RuntimeError("Prompt measurement requires messages")
        characters = 0
        for document in encode_messages(messages):
            characters += len(str(document.get("content", "")))
        self.container.characters = CharacterCount(characters)
        return self

    def approximate(self) -> Self:
        """Require measured characters; tokens=total_characters//4, not sum of floors."""
        if self.container.characters is None:
            raise RuntimeError("Prompt approximation requires measured characters")
        self.container.tokens = EstimatedTokens(self.container.characters // 4)
        return self

    def materialize(self) -> PromptEstimate:
        if self.container.characters is None or self.container.tokens is None:
            raise RuntimeError("Prompt estimate requires completed measurement")
        return PromptEstimate(self.container.characters, self.container.tokens)

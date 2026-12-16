from typing import Self

from backend_logic.llm.request.contracts import Message
from backend_logic.sessions.turn.draft.contracts import InputDraft

from ..user.tail import run as tailing
from .container import Container
from .contracts import MessagesProbe


class Pipe:
    def __init__(self) -> None:
        self.container = Container()

    @classmethod
    def get(cls, initial: InputDraft) -> Self:
        pipe = cls()
        pipe.container.input = initial
        return pipe

    def prepare_tail(self) -> Self:
        if self.container.input is None:
            raise RuntimeError("Messages probe requires an isolated input draft")
        self.container.tail = tailing.run(self.container.input)
        return self

    def compose_messages(self) -> Self:
        """Pair the S8 system text with the S14 user text, in the Source order."""
        if self.container.tail is None:
            raise RuntimeError("Message composition requires the actual tail probe")
        prepared = self.container.tail.scene.history.prefix.forced.prepared
        self.container.messages = (
            Message("system", prepared.system.system),
            Message("user", self.container.tail.prompt.text),
        )
        return self

    def materialize(self) -> MessagesProbe:
        if self.container.tail is None or self.container.messages is None:
            raise RuntimeError("Messages probe has not completed")
        return MessagesProbe(self.container.tail, self.container.messages)

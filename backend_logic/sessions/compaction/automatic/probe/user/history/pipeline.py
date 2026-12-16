from typing import Self

from backend_logic.roles.director.prompts.user.history import run as rendering
from backend_logic.roles.director.prompts.user.history.contracts import Input as HistoryInput
from backend_logic.sessions.turn.draft.contracts import InputDraft

from ..prefix import run as prefixing
from .container import Container
from .contracts import HistoryProbe


class Pipe:
    def __init__(self) -> None:
        self.container = Container()

    @classmethod
    def get(cls, initial: InputDraft) -> Self:
        pipe = cls()
        pipe.container.input = initial
        return pipe

    def prepare_prefix(self) -> Self:
        if self.container.input is None:
            raise RuntimeError("History probe requires an isolated input draft")
        self.container.prefix = prefixing.run(self.container.input)
        return self

    def render_history(self) -> Self:
        if self.container.input is None or self.container.prefix is None:
            raise RuntimeError("History rendering requires the actual prefix probe")
        context = self.container.prefix.forced.prepared.context
        self.container.history = rendering.run(
            HistoryInput(
                self.container.prefix.prefix,
                context.references,
                context.history,
                context.event_lines,
            )
        )
        return self

    def materialize(self) -> HistoryProbe:
        if self.container.prefix is None or self.container.history is None:
            raise RuntimeError("History probe has not completed")
        return HistoryProbe(self.container.prefix, self.container.history)

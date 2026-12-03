from typing import Self

from backend_logic.roles.director.local.capture.contracts import LocalContext

from .container import Container
from .contracts import Window


class Pipe:
    def __init__(self) -> None:
        self.container = Container()

    @classmethod
    def get(cls, initial: LocalContext) -> Self:
        pipe = cls()
        pipe.container.input = initial
        return pipe

    def copy_history(self) -> Self:
        """Require input; create a list, retaining each captured row's identity."""
        if self.container.input is None:
            raise RuntimeError("Unbounded history copy requires input")
        self.container.history = list(self.container.input.history)
        return self

    def retain_events(self) -> Self:
        """Require input/history; retain the actual event tuple without filtering."""
        if self.container.input is None or self.container.history is None:
            raise RuntimeError("Unbounded events require input and copied history")
        self.container.event_lines = self.container.input.event_lines
        return self

    def materialize(self) -> Window:
        if (
            self.container.input is None
            or self.container.history is None
            or self.container.event_lines is None
        ):
            raise RuntimeError("Unbounded local window has not completed")
        return Window(self.container.history, self.container.event_lines)

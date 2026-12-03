from typing import Self

from .container import Container
from .contracts import Input, PlanningContext
from .decisions.capture import run as capturing
from .decisions.describe import run as decisions
from .direction.describe import run as direction
from .direction.describe.contracts import Input as DirectionInput


class Pipe:
    def __init__(self) -> None:
        self.container = Container()

    @classmethod
    def get(cls, initial: Input) -> Self:
        pipe = cls()
        pipe.container.input = initial
        return pipe

    def capture_decisions(self) -> Self:
        if self.container.input is None:
            raise RuntimeError("Planning requires input")
        self.container.decision_context = capturing.run(self.container.input.capture)
        return self

    def describe_direction(self) -> Self:
        if self.container.input is None or self.container.decision_context is None:
            raise RuntimeError("Direction requires decision capture")
        initial = self.container.input
        if initial.direction is not None or initial.capture.front_id is not None:
            self.container.direction_lines = direction.run(
                DirectionInput(
                    initial.direction,
                    initial.capture.front_state,
                    initial.capture.characters,
                    initial.capture.front_id,
                )
            )
        else:
            self.container.direction_lines = None
        self.container.direction_described = True
        return self

    def project_decisions(self) -> Self:
        if self.container.decision_context is None or not self.container.direction_described:
            raise RuntimeError("Decision projection requires direction selection")
        self.container.decision_lines = decisions.run(self.container.decision_context)
        return self

    def compose(self) -> Self:
        if self.container.input is None or self.container.decision_lines is None:
            raise RuntimeError("Planning composition requires projected decisions")
        self.container.director_lines = (
            self.container.input.extra_context + self.container.decision_lines
        )
        return self

    def materialize(self) -> PlanningContext:
        if (
            self.container.decision_context is None
            or not self.container.direction_described
            or self.container.director_lines is None
        ):
            raise RuntimeError("Planning context has not completed")
        return PlanningContext(
            self.container.decision_context,
            self.container.director_lines,
            self.container.direction_lines,
        )

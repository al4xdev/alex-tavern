from copy import deepcopy
from typing import Self

from ...contracts import FrontEvent
from ..validate import run as validating
from ..validate.contracts import Input as ValidationInput
from .container import Container
from .contracts import Input


class Pipe:
    def __init__(self) -> None:
        self.container = Container()

    @classmethod
    def get(cls, initial: Input) -> Self:
        pipe = cls()
        pipe.container.input = initial
        return pipe

    def order_occurrences(self) -> Self:
        if self.container.input is None:
            raise RuntimeError("Witnessed occurrences require input")

        def turn(event: FrontEvent) -> int:
            return event.turn_number

        self.container.ordered = sorted(self.container.input.events, key=turn)
        return self

    def select_and_validate(self) -> Self:
        if self.container.input is None or self.container.ordered is None:
            raise RuntimeError("Witness selection requires ordered occurrences")
        selected: list[FrontEvent] = []
        seen: set[str] = set()
        for event in self.container.ordered:
            if self.container.input.viewer_id not in event.witness_ids or event.event_id in seen:
                continue
            candidate = deepcopy(event)
            validating.run(ValidationInput(candidate))
            if not candidate.event_id.strip() or not candidate.public_reference.strip():
                raise ValueError("Visible event requires occurrence and public references")
            seen.add(candidate.event_id)
            selected.append(candidate)
        self.container.output = selected
        return self

    def materialize(self) -> list[FrontEvent]:
        if self.container.output is None:
            raise RuntimeError("Witnessed occurrences have not completed")
        return self.container.output

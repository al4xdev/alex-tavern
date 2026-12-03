from typing import Self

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

    def validate_records(self) -> Self:
        if self.container.input is None:
            raise RuntimeError("History reference validation requires input")
        initial = self.container.input
        for item in initial.history.inputs:
            for record in item.records:
                if record.speaker != "Narrator":
                    initial.references.public(record.speaker)
                for identity in record.audience or []:
                    initial.references.public(identity)
        self.container.checked = True
        return self

    def materialize(self) -> None:
        if self.container.input is None or not self.container.checked:
            raise RuntimeError("History references have not been validated")

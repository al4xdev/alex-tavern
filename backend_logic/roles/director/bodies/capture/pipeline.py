from typing import Self

from backend_logic.roles.director.references.capture import run as references
from backend_logic.roles.director.references.capture.contracts import Input as ReferenceInput

from .container import Container
from .contracts import CapturedBody, Input


class Pipe:
    def __init__(self) -> None:
        self.container = Container()

    @classmethod
    def get(cls, initial: Input) -> Self:
        pipe = cls()
        pipe.container.input = initial
        return pipe

    def capture_references(self) -> Self:
        if self.container.input is None:
            raise RuntimeError("Body references require input")
        self.container.references = references.run(
            ReferenceInput(self.container.input.characters, self.container.input.scene)
        )
        return self

    def capture_bodies(self) -> Self:
        """Require references; all present bodies in cast order, including outside focus."""
        if self.container.input is None or self.container.references is None:
            raise RuntimeError("Body capture requires input and references")
        self.container.bodies = tuple(
            CapturedBody(
                identity,
                self.container.references.public(identity),
                self.container.input.characters[identity].body.outfit,
                self.container.input.characters[identity].body.physical_description,
            )
            for identity in self.container.references.present
        )
        return self

    def materialize(self) -> tuple[CapturedBody, ...]:
        if self.container.references is None or self.container.bodies is None:
            raise RuntimeError("Body capture has not completed")
        return self.container.bodies

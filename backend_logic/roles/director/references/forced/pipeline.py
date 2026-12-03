from typing import Self

from .container import Container
from .contracts import ForcedReference, Input


class Pipe:
    def __init__(self) -> None:
        self.container = Container()

    @classmethod
    def get(cls, initial: Input) -> Self:
        pipe = cls()
        pipe.container.input = initial
        return pipe

    def resolve(self) -> Self:
        """Preserve references; pass None/Narrator, reject absence, otherwise use public."""
        initial = self.container.input
        if initial is None:
            raise RuntimeError("Forced resolution requires input")
        identity = initial.identity
        if identity is None or identity == "Narrator":
            self.container.forced = ForcedReference(identity)
        else:
            if identity not in initial.references.present:
                raise ValueError("Forced actor is not present")
            self.container.forced = ForcedReference(initial.references.public(identity))
        return self

    def materialize(self) -> ForcedReference:
        if self.container.forced is None:
            raise RuntimeError("Forced reference has not been resolved")
        return self.container.forced

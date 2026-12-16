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

    def assess(self) -> Self:
        """Source perception26–42. No graph or either missing position => shared space.

        Otherwise same zone or ONE edge witness-zone→subject-zone. No reverse or
        transitive closure. Does NOT admit cast/presence, sight, identity, body access
        or a stored audience; callers own those distinct preconditions. Pure/no mutation.
        Missing input RuntimeError; set audible (False is a completed result).
        """
        initial = self.container.input
        if initial is None:
            raise RuntimeError("Hearing requires input before assessment")
        witness_zone = initial.positions.get(initial.witness)
        subject_zone = initial.positions.get(initial.subject)
        self.container.audible = (
            not initial.zones
            or witness_zone is None
            or subject_zone is None
            or witness_zone == subject_zone
            or subject_zone in initial.zones.get(witness_zone, [])
        )
        return self

    def materialize(self) -> bool:
        if self.container.audible is None:
            raise RuntimeError("Hearing requires a completed assessment")
        return self.container.audible

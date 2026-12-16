from typing import Self

from backend_logic.roles.director.references.forced import run as forcing
from backend_logic.roles.director.references.forced.contracts import Input as ForcedInput
from backend_logic.sessions.turn.draft.contracts import InputDraft

from ..prepare import run as preparing
from .container import Container
from .contracts import ForcedProbe


class Pipe:
    def __init__(self) -> None:
        self.container = Container()

    @classmethod
    def get(cls, initial: InputDraft) -> Self:
        pipe = cls()
        pipe.container.input = initial
        return pipe

    def prepare_user(self) -> Self:
        if self.container.input is None:
            raise RuntimeError("Forced probe requires an isolated input draft")
        self.container.prepared = preparing.run(self.container.input)
        return self

    def resolve_forced(self) -> Self:
        if self.container.input is None or self.container.prepared is None:
            raise RuntimeError("Forced resolution requires the actual prepared probe")
        self.container.forced = forcing.run(
            ForcedInput(
                self.container.prepared.context.references,
                self.container.input.move.effective_force_speaker,
            )
        )
        return self

    def materialize(self) -> ForcedProbe:
        if self.container.prepared is None or self.container.forced is None:
            raise RuntimeError("Forced probe has not completed")
        return ForcedProbe(self.container.prepared, self.container.forced)

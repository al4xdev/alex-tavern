from typing import Self

from backend_logic.roles.director.prompts.user.prefix import run as rendering
from backend_logic.roles.director.prompts.user.prefix.contracts import Input as PrefixInput
from backend_logic.sessions.turn.draft.contracts import InputDraft

from ..forced import run as forcing
from .container import Container
from .contracts import PrefixProbe


class Pipe:
    def __init__(self) -> None:
        self.container = Container()

    @classmethod
    def get(cls, initial: InputDraft) -> Self:
        pipe = cls()
        pipe.container.input = initial
        return pipe

    def prepare_forced(self) -> Self:
        if self.container.input is None:
            raise RuntimeError("Prefix probe requires an isolated input draft")
        self.container.forced = forcing.run(self.container.input)
        return self

    def render_prefix(self) -> Self:
        if self.container.input is None or self.container.forced is None:
            raise RuntimeError("Prefix rendering requires the actual forced probe")
        state = self.container.input.state
        prepared = self.container.forced.prepared
        local = prepared.system.captured.local
        self.container.prefix = rendering.run(
            PrefixInput(
                state.characters,
                state.scene,
                prepared.context.references,
                None if local is None else local.actors,
                prepared.context.story_summary,
            )
        )
        return self

    def materialize(self) -> PrefixProbe:
        if self.container.forced is None or self.container.prefix is None:
            raise RuntimeError("Prefix probe has not completed")
        return PrefixProbe(self.container.forced, self.container.prefix)

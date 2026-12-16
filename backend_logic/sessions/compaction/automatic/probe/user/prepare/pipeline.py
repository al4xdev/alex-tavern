from typing import Self

from backend_logic.roles.director.prompts.user.prepare import run as preparing
from backend_logic.roles.director.prompts.user.prepare.contracts import Input as PreparationInput
from backend_logic.sessions.turn.draft.contracts import InputDraft

from ...system import run as system
from .container import Container
from .contracts import PreparedProbe


class Pipe:
    def __init__(self) -> None:
        self.container = Container()

    @classmethod
    def get(cls, initial: InputDraft) -> Self:
        pipe = cls()
        pipe.container.input = initial
        return pipe

    def render_system(self) -> Self:
        if self.container.input is None:
            raise RuntimeError("Prepared probe requires an isolated input draft")
        self.container.system = system.run(self.container.input)
        return self

    def prepare_user(self) -> Self:
        if self.container.input is None or self.container.system is None:
            raise RuntimeError("User preparation requires the actual system probe")
        state = self.container.input.state
        captured = self.container.system.captured
        self.container.context = preparing.run(
            PreparationInput(
                state.characters,
                state.scene,
                state.history,
                captured.physical,
                captured.local,
                state.story_summary,
                captured.planning.planning.direction_lines,
                captured.planning.planning.director_lines,
            )
        )
        return self

    def materialize(self) -> PreparedProbe:
        if self.container.system is None or self.container.context is None:
            raise RuntimeError("Prepared probe has not completed")
        return PreparedProbe(self.container.system, self.container.context)

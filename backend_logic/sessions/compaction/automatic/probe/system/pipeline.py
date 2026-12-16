from typing import Self

from backend_logic.roles.director.prompts.system import run as rendering
from backend_logic.roles.director.prompts.system.contracts import Input as SystemInput
from backend_logic.roles.director.references.capture import run as references
from backend_logic.roles.director.references.capture.contracts import Input as ReferenceInput
from backend_logic.sessions.turn.draft.contracts import InputDraft

from ..capture import run as capturing
from .container import Container
from .contracts import SystemProbe


class Pipe:
    def __init__(self) -> None:
        self.container = Container()

    @classmethod
    def get(cls, initial: InputDraft) -> Self:
        pipe = cls()
        pipe.container.input = initial
        return pipe

    def capture_probe(self) -> Self:
        if self.container.input is None:
            raise RuntimeError("System probe requires an isolated input draft")
        self.container.captured = capturing.run(self.container.input)
        return self

    def capture_references(self) -> Self:
        if self.container.input is None or self.container.captured is None:
            raise RuntimeError("System references require the completed probe capture")
        state = self.container.input.state
        self.container.references = references.run(ReferenceInput(state.characters, state.scene))
        return self

    def project_present(self) -> Self:
        if self.container.references is None:
            raise RuntimeError("Public roster requires admitted references")
        self.container.present_names = tuple(
            self.container.references.public(identity)
            for identity in self.container.references.present
        )
        return self

    def render_system(self) -> Self:
        if (
            self.container.input is None
            or self.container.captured is None
            or self.container.references is None
            or self.container.present_names is None
        ):
            raise RuntimeError("System rendering requires the capture and public roster")
        self.container.system = rendering.run(
            SystemInput(
                self.container.present_names,
                self.container.input.state.narrator_directives,
            )
        )
        return self

    def materialize(self) -> SystemProbe:
        if (
            self.container.captured is None
            or self.container.references is None
            or self.container.present_names is None
            or self.container.system is None
        ):
            raise RuntimeError("System probe has not completed")
        return SystemProbe(self.container.captured, self.container.system)

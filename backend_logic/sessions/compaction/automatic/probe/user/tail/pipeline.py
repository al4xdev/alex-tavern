from typing import Self

from backend_logic.roles.director.prompts.user.tail import run as rendering
from backend_logic.roles.director.prompts.user.tail.contracts import Input as TailInput
from backend_logic.sessions.turn.draft.contracts import InputDraft

from ..scene import run as sceneing
from .container import Container
from .contracts import TailProbe


class Pipe:
    def __init__(self) -> None:
        self.container = Container()

    @classmethod
    def get(cls, initial: InputDraft) -> Self:
        pipe = cls()
        pipe.container.input = initial
        return pipe

    def prepare_scene(self) -> Self:
        if self.container.input is None:
            raise RuntimeError("Tail probe requires an isolated input draft")
        self.container.scene = sceneing.run(self.container.input)
        return self

    def render_tail(self) -> Self:
        if self.container.scene is None:
            raise RuntimeError("Tail rendering requires the actual scene probe")
        prepared = self.container.scene.history.prefix.forced.prepared
        self.container.prompt = rendering.run(
            TailInput(
                self.container.scene.scene,
                prepared.context.direction_lines,
                # The automatic probe never carries an upcoming-event hint; the Source
                # builder is called without one here, not with a stored empty value.
                "",
                prepared.context.extra_context,
                self.container.scene.history.prefix.forced.forced,
            )
        )
        return self

    def materialize(self) -> TailProbe:
        if self.container.scene is None or self.container.prompt is None:
            raise RuntimeError("Tail probe has not completed")
        return TailProbe(self.container.scene, self.container.prompt)

from typing import Self

from backend_logic.roles.director.prompts.user.scene import run as rendering
from backend_logic.roles.director.prompts.user.scene.contracts import Input as SceneInput
from backend_logic.sessions.turn.draft.contracts import InputDraft

from ..history import run as historizing
from .container import Container
from .contracts import SceneProbe


class Pipe:
    def __init__(self) -> None:
        self.container = Container()

    @classmethod
    def get(cls, initial: InputDraft) -> Self:
        pipe = cls()
        pipe.container.input = initial
        return pipe

    def prepare_history(self) -> Self:
        if self.container.input is None:
            raise RuntimeError("Scene probe requires an isolated input draft")
        self.container.history = historizing.run(self.container.input)
        return self

    def render_scene(self) -> Self:
        if self.container.input is None or self.container.history is None:
            raise RuntimeError("Scene rendering requires the actual history probe")
        state = self.container.input.state
        prepared = self.container.history.prefix.forced.prepared
        captured = prepared.system.captured
        local = captured.local
        self.container.scene = rendering.run(
            SceneInput(
                self.container.history.history,
                state.characters,
                state.scene,
                prepared.context.references,
                captured.physical,
                None if local is None else local.actors,
            )
        )
        return self

    def materialize(self) -> SceneProbe:
        if self.container.history is None or self.container.scene is None:
            raise RuntimeError("Scene probe has not completed")
        return SceneProbe(self.container.history, self.container.scene)

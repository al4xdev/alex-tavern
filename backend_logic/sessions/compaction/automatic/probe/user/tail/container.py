from dataclasses import dataclass

from backend_logic.roles.director.prompts.user.tail.contracts import UserPrompt
from backend_logic.sessions.turn.draft.contracts import InputDraft

from ..scene.contracts import SceneProbe


@dataclass
class Container:
    input: InputDraft | None = None
    scene: SceneProbe | None = None
    prompt: UserPrompt | None = None

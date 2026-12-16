from dataclasses import dataclass

from backend_logic.roles.director.prompts.user.scene.contracts import UserScene
from backend_logic.sessions.turn.draft.contracts import InputDraft

from ..history.contracts import HistoryProbe


@dataclass
class Container:
    input: InputDraft | None = None
    history: HistoryProbe | None = None
    scene: UserScene | None = None

from backend_logic.sessions.turn.draft.contracts import InputDraft

from .contracts import SceneProbe
from .pipeline import Pipe


def run(initial: InputDraft) -> SceneProbe:
    return Pipe.get(initial).prepare_history().render_scene().materialize()

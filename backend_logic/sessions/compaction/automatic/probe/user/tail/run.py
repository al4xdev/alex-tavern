from backend_logic.sessions.turn.draft.contracts import InputDraft

from .contracts import TailProbe
from .pipeline import Pipe


def run(initial: InputDraft) -> TailProbe:
    return Pipe.get(initial).prepare_scene().render_tail().materialize()

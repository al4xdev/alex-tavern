from backend_logic.sessions.turn.draft.contracts import InputDraft

from .contracts import HistoryProbe
from .pipeline import Pipe


def run(initial: InputDraft) -> HistoryProbe:
    return Pipe.get(initial).prepare_prefix().render_history().materialize()

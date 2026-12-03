from backend_logic.sessions.turn.draft.contracts import InputDraft

from .contracts import PrefixProbe
from .pipeline import Pipe


def run(initial: InputDraft) -> PrefixProbe:
    return Pipe.get(initial).prepare_forced().render_prefix().materialize()

from backend_logic.sessions.turn.draft.contracts import InputDraft

from .contracts import MessagesProbe
from .pipeline import Pipe


def run(initial: InputDraft) -> MessagesProbe:
    return Pipe.get(initial).prepare_tail().compose_messages().materialize()

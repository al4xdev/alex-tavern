from backend_logic.sessions.turn.draft.contracts import InputDraft

from .contracts import ForcedProbe
from .pipeline import Pipe


def run(initial: InputDraft) -> ForcedProbe:
    """Caller holds the session lock and exclusively owns this single draft."""
    return Pipe.get(initial).prepare_user().resolve_forced().materialize()

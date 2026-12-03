from backend_logic.sessions.turn.draft.contracts import InputDraft

from .contracts import PreparedProbe
from .pipeline import Pipe


def run(initial: InputDraft) -> PreparedProbe:
    """Caller holds the session lock and exclusively owns this single draft."""
    return Pipe.get(initial).render_system().prepare_user().materialize()

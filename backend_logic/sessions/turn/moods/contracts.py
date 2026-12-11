from dataclasses import dataclass

from backend_logic.roles.director.beat.contracts import DirectorBeatProposal
from backend_logic.sessions.state.contracts import SessionState


@dataclass(frozen=True, repr=False)
class Input:
    """The turn's isolated draft after this beat's narration and replies, and its proposal.

    Precondition: the caller holds the session lock; the beat was accepted (not rolled
    back as empty). Postcondition checked by the caller: the returned draft keeps the
    admitted physical and front state of this beat unchanged.
    """

    state: SessionState
    proposal: DirectorBeatProposal

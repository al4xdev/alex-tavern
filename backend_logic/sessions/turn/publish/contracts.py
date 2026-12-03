from dataclasses import dataclass

from ...compaction.checkpoint.contracts import Checkpoint
from ...state.contracts import SessionState
from ...state.history import UndoSnapshot


@dataclass(frozen=True, repr=False)
class Input:
    """Caller holds lock; planning/hooks/front admission precede this candidate.

    Revision must already be base+1 and ALL records of turn_number stamped with the
    same pre-input anchor. This type does not itself prove those invariants.
    Reports and errors are the shared `sessions.publish` ones.
    """

    candidate: SessionState
    base_revision: int
    turn_number: int
    anchor: UndoSnapshot
    checkpoint: Checkpoint | None

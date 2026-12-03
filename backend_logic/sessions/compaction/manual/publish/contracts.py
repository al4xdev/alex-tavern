from dataclasses import dataclass

from ....state.contracts import SessionState
from ...checkpoint.contracts import Checkpoint


@dataclass(frozen=True, repr=False)
class Input:
    """The adopted candidate (revision already base+1, new entry on the stack top).

    Caller holds the session lock. Source `_save_compaction` checks (runner.py 3546-3557):
    the stack top names this checkpoint and was committed at the candidate's revision, and
    the checkpoint itself passes `checkpoint_history_before`.
    """

    candidate: SessionState
    base_revision: int
    checkpoint: Checkpoint

from dataclasses import dataclass

from ...compaction.checkpoint.contracts import Checkpoint
from ...state.contracts import SessionState


@dataclass(frozen=True, repr=False)
class Input:
    state: SessionState
    # Caller loads ONLY the selected input's checkpoint, if it owns one.
    checkpoint: Checkpoint | None


@dataclass(frozen=True)
class NoUndo:
    """No retained input anchor, including an empty suffix after manual compaction."""


@dataclass(frozen=True, repr=False)
class UndoDraft:
    candidate: SessionState
    removed_turn_number: int
    removed_records: int
    # The candidate/committed seams, one revision advance and publication: the parent.


type Output = NoUndo | UndoDraft

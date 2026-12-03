from dataclasses import dataclass

from ...state.contracts import SessionState
from ...state.history import HistoryRecord, UndoSnapshot
from ..input.contracts import CheckedSubmission, ResolvedInput


@dataclass(frozen=True, repr=False)
class Input:
    state: SessionState
    checked: CheckedSubmission


@dataclass(frozen=True, repr=False)
class PreparedInput:
    """Private post-filter baseline and pending texts, NOT acceptance or a model payload.

    Parent retains this frame to discard an unaccepted compacted draft. Revision
    and logical step are captured once. Do not hand its mutable fields to code that
    owns a different draft; draft.run copies them. External audit effects survive.
    """

    before: SessionState
    base_revision: int
    turn_number: int
    anchor: UndoSnapshot
    move: ResolvedInput
    records: list[HistoryRecord]

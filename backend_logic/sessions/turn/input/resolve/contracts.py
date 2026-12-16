from dataclasses import dataclass

from ....state.contracts import SessionState
from ..contracts import CheckedSubmission


@dataclass(frozen=True, repr=False)
class Input:
    state: SessionState
    turn_number: int
    checked: CheckedSubmission

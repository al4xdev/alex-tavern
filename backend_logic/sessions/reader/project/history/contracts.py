from dataclasses import dataclass

from ....state.history import HistoryRecord, InputHistory
from ..contracts import Scope


@dataclass(frozen=True, repr=False)
class Input:
    history: InputHistory
    scope: Scope


@dataclass(frozen=True, repr=False)
class VisibleRecord:
    turn_number: int
    record: HistoryRecord

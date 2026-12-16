from dataclasses import dataclass

from ...state.contracts import SessionState
from ...state.history import HistoryRecord, UndoSnapshot
from ..input.contracts import ResolvedInput
from .contracts import Input


@dataclass(repr=False)
class Container:
    input: Input | None = None
    before: SessionState | None = None
    base_revision: int | None = None
    turn_number: int | None = None
    move: ResolvedInput | None = None
    anchor: UndoSnapshot | None = None
    records: list[HistoryRecord] | None = None

from dataclasses import dataclass
from typing import Protocol

from ..reader.contracts import ReaderState
from ..state.contracts import SessionId


@dataclass(frozen=True)
class Input:
    session_id: SessionId


@dataclass(frozen=True)
class UndoRecord:
    """Source `log_undo(session_id, turn_number, removed)`."""

    session_id: SessionId
    turn_number: int
    removed: int


class UndoLog(Protocol):
    def record(self, entry: UndoRecord) -> None: ...


@dataclass(frozen=True)
class NothingToUndo:
    """Source `{"undone": False}`: no retained input; nothing is written or logged."""


@dataclass(frozen=True, repr=False)
class Undone:
    """Source `{"undone": True, "state": <presented state>}`."""

    state: ReaderState
    revision: int


type Output = NothingToUndo | Undone

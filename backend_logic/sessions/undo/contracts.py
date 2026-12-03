from dataclasses import dataclass
from typing import Protocol

from ..reader.contracts import ReaderState
from ..state.contracts import SessionId, SessionState


@dataclass(frozen=True)
class Input:
    session_id: SessionId


@dataclass(frozen=True)
class UndoContext:
    """Source context `turn_number, removed, runner` minus the Runner. `removed` counts the
    undone input's TEXT records (0 for a recordless input), as the Source counted rows."""

    turn_number: int
    removed: int


class BeforeCommit(Protocol):
    """`undo.before_commit` (Source hooks.filter): receives a detached restored candidate at
    the BASE revision and returns the state to publish. The plugin runtime owns the Source
    filter semantics (a handler returning None keeps its draft; a failing handler is
    isolated). Whatever this port raises propagates and nothing is written."""

    async def __call__(self, state: SessionState, context: UndoContext) -> SessionState: ...


@dataclass(frozen=True, repr=False)
class AfterCommitContext:
    """Source `{"game": game, "turn_number": ..., "removed": ...}`; `state` is a detached
    copy of what was published."""

    state: SessionState
    turn_number: int
    removed: int


class AfterCommit(Protocol):
    """`undo.after_commit`. Runs after the state is durable, BEFORE the undo log (Source
    order), under the lock. Whatever this port raises propagates as a post-commit failure;
    the undo is never redone."""

    async def __call__(self, context: AfterCommitContext) -> None: ...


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

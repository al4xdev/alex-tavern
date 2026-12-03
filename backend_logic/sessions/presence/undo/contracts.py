from dataclasses import dataclass
from typing import Literal, Protocol

from backend_logic.world.characters.contracts import ActorId

from ...state.contracts import SessionId


@dataclass(frozen=True, repr=False)
class Input:
    session_id: SessionId


@dataclass(frozen=True)
class PresenceUndoRecord:
    """Source `log_presence_undo` fields."""

    session_id: SessionId
    restored: bool
    reason: str
    turn_number: int


class PresenceUndoLog(Protocol):
    def record(self, entry: PresenceUndoRecord) -> None: ...


@dataclass(frozen=True)
class NotRestored:
    restored: Literal[False]
    reason: str
    remaining_undo_depth: int


@dataclass(frozen=True, repr=False)
class Restored:
    restored: Literal[True]
    present_characters: list[ActorId | Literal["Player"]]
    revision: int
    remaining_undo_depth: int


type Output = NotRestored | Restored

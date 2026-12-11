from dataclasses import dataclass
from typing import Protocol

from ...state.contracts import SessionId


@dataclass(frozen=True)
class Input:
    session_id: SessionId


@dataclass(frozen=True)
class Restored:
    """Source keys restored/undone True, compaction_id, restored_records (text records
    brought back), history_length (text records after), preserved_through_turn,
    remaining_undo_depth. The Source `plugin_conflicts` list is gone with plugin_state."""

    compaction_id: str
    restored_records: int
    history_length: int
    preserved_through_turn: int
    remaining_undo_depth: int


@dataclass(frozen=True)
class NotRestored:
    """Source restored/undone False with its reason; the unresolved plugin-conflict branch
    is gone with plugin_state (schema36)."""

    reason: str
    remaining_undo_depth: int


type Output = Restored | NotRestored


@dataclass(frozen=True)
class RestoreRecord:
    """Source `log_restore_compaction(session_id, restored, reason, turn_number)`; the
    turn is the last input before the restore (0 with no history)."""

    session_id: SessionId
    restored: bool
    reason: str
    turn_number: int


class RestoreLog(Protocol):
    def record(self, entry: RestoreRecord) -> None: ...

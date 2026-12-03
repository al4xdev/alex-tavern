from dataclasses import dataclass
from typing import Protocol

from backend_logic.storage.files import JsonValue

from ...state.contracts import SessionId, SessionState


@dataclass(frozen=True)
class Input:
    session_id: SessionId


@dataclass(frozen=True, repr=False)
class ConflictContext:
    """Source context `paths, checkpoint_id, runner` minus the Runner: a resolver needs
    neither the engine nor another plugin's namespace to settle its own conflict."""

    paths: list[str]
    checkpoint_id: str


class ConflictResolvers(Protocol):
    """`compaction.undo_conflict`, one plugin at a time (Source hooks.filter_for_plugin).

    `resolve` receives a detached copy of the plugin's CURRENT namespace (None when absent).
    Returning None removes the namespace. The plugin runtime owns the Source filter
    semantics: a handler that returns None keeps its draft, so only an absent namespace
    left untouched resolves to None. A ValueError is a refused restore; anything else
    propagates out of the operation, as in the Source.
    """

    def owns(self, plugin_id: str) -> bool: ...

    async def resolve(
        self, plugin_id: str, namespace: JsonValue, context: ConflictContext
    ) -> JsonValue: ...


@dataclass(frozen=True)
class Restored:
    """Source keys restored/undone True, compaction_id, restored_records (text records
    brought back), history_length (text records after), preserved_through_turn,
    remaining_undo_depth, plugin_conflicts [] (always empty on success)."""

    compaction_id: str
    restored_records: int
    history_length: int
    preserved_through_turn: int
    remaining_undo_depth: int


@dataclass(frozen=True)
class NotRestored:
    """Source restored/undone False. `plugin_conflicts` is present (sorted plugin ids) only
    for the unresolved-conflict branch, exactly as in the Source dict."""

    reason: str
    remaining_undo_depth: int
    plugin_conflicts: tuple[str, ...] | None = None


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


@dataclass(frozen=True, repr=False)
class AfterCommitContext:
    """Source `{"game": load_game(session_id), "result": result}`: a fresh reload."""

    state: SessionState
    result: Restored


class AfterCommit(Protocol):
    """`compaction.restore_after_commit`. Runs after the state is durable and the log is
    written, still under the lock; the plugin runtime isolates each plugin's failure."""

    async def __call__(self, context: AfterCommitContext) -> None: ...

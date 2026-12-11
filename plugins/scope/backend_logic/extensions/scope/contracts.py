from dataclasses import dataclass
from typing import Literal

from backend_logic.sessions.state.contracts import SessionId
from backend_logic.world.characters.contracts import ActorId

# One value per wrapped operation entry run (docs/design/plugin-seams.md).
type OperationKind = Literal[
    "turn",
    "suggestions",
    "opening-suggestions",
    "state",
    "history",
    "setup",
    "undo",
    "compaction",
    "restore",
    "start",
    "presentation-retry",
    "command",
]


@dataclass(frozen=True)
class OperationScope:
    """What is known about the session operation the calling code runs in.

    `turn_number` is the session's next turn number (`1` for an empty history) as the
    operation loaded it under its lock: the turn a turn plays, the number a command or a
    suggestion shares. It is None until that load (always None for a start).
    `operation_id` is the id the operation minted or re-presents, None until minted: a
    command and a turn's retained presentation mint theirs under the lock (a turn only after
    its commit), suggestions and openings before presenting, a presentation retry re-uses
    the retained id; reads, setup, undo, compaction, restore and start have none. `viewer` is the
    controlled character as loaded, updated when the operation publishes the session; it is
    program-only knowledge and must never reach model-facing or reader text.
    """

    session_id: SessionId
    turn_number: int | None
    operation_id: str | None
    kind: OperationKind
    viewer: ActorId | None


class ScopeUnavailableError(RuntimeError):
    """No session operation is running here (or a start has not minted its session id)."""


class SlotEmptyError(LookupError):
    """The slot holds no value for the current operation."""

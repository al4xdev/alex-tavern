from dataclasses import dataclass
from typing import Protocol

from backend_logic.llm.estimate.contracts import EstimatedTokens
from backend_logic.runtime.config.providers.contracts import TokenCount

from ...state.contracts import SessionId, SessionState
from ..prepare.contracts import Compacted, Trigger


@dataclass(frozen=True)
class CompactRecord:
    """Source `log_compact` arguments (debug_log.py 498-522); the envelope adds `ts`.

    `turn_number` is the cutoff for a manual run and `max_turn_number + 1` (the turn that
    owns the checkpoint) for an automatic one (runner.py 3595-3599).
    """

    session_id: SessionId
    turn_number: int
    trigger: Trigger
    checkpoint_id: str
    cutoff_turn_number: int
    evicted_records: int
    kept_records: int
    estimated_context: EstimatedTokens | None
    threshold: TokenCount | None


class CompactLog(Protocol):
    def record(self, entry: CompactRecord) -> None: ...


@dataclass(frozen=True, repr=False)
class Input:
    """A compaction that is ALREADY durable; the caller still holds the session lock.

    `state` is the published candidate. The unit counts repeat the preparation's.
    """

    state: SessionState
    result: Compacted
    max_turn_number: int
    completed_units: int
    total_units: int


type Output = Compacted

from dataclasses import dataclass

from backend_logic.llm.evidence.journal.contracts import JournalLine

from ...state.contracts import SessionId


@dataclass(frozen=True)
class Input:
    session_id: SessionId
    # 1..1000, checked by the journal tail reader before any lock is awaited.
    limit: int


@dataclass(frozen=True, repr=False)
class Output:
    """Owner-private sanitized evidence, newest last; never reader/model material."""

    entries: tuple[JournalLine, ...]

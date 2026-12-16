from dataclasses import dataclass, field
from typing import Literal

from backend_logic.llm.evidence.journal.decode.contracts import RecordedRequest

from ....state.contracts import SessionId
from ..contracts import ArchivedSource


@dataclass(frozen=True, repr=False)
class Input:
    session_id: SessionId
    agent: str
    turn_number: int | None
    occurrence: int
    archived: ArchivedSource | None


@dataclass(frozen=True, repr=False)
class Source:
    """One selected dispatched attempt (log) or verified archive, re-admitted for replay."""

    session_id: str
    agent: str
    turn_number: int
    kind: Literal["log", "archive"]
    request: RecordedRequest = field(repr=False)
    payload_sha256: str

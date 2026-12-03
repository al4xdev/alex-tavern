from dataclasses import dataclass

from backend_logic.sessions.state.contracts import SessionId

from ...contracts import SanitizedRecord


@dataclass(frozen=True, repr=False)
class Input:
    # Routing identity chooses the file; the record keeps its own sanitized fields.
    session_id: SessionId
    record: SanitizedRecord


@dataclass(frozen=True)
class Receipt:
    """Bytes handed to the kernel in one O_APPEND descriptor; NOT an fsync claim."""

    size_bytes: int

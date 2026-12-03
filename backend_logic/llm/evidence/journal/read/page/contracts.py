from dataclasses import dataclass

from backend_logic.sessions.state.contracts import SessionId


@dataclass(frozen=True)
class Input:
    session_id: SessionId
    # Preconditions checked by the pipe: offset >= 0, limit in 1..1000.
    offset: int
    limit: int

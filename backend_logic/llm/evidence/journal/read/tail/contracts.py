from dataclasses import dataclass

from backend_logic.sessions.state.contracts import SessionId


@dataclass(frozen=True)
class Input:
    session_id: SessionId
    # Precondition checked by the pipe: 1..1000 (source MAX_READ_LIMIT).
    limit: int

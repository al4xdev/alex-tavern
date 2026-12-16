from dataclasses import dataclass

from ...state.contracts import SessionId


@dataclass(frozen=True)
class Input:
    session_id: SessionId
    # offset >= 0 and limit 1..1000, checked by the journal page reader before locking.
    offset: int
    limit: int

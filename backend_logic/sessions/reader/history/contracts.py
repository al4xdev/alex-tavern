from dataclasses import dataclass

from ...state.contracts import SessionId


@dataclass(frozen=True, repr=False)
class Input:
    session_id: SessionId
    limit: int = 50

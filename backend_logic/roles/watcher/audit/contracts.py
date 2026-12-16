from dataclasses import dataclass

from backend_logic.sessions.state.contracts import SessionState

AGENT = "watcher:delta_audit"
SCHEMA_NAME = "watcher_delta_audit"


@dataclass(frozen=True, repr=False)
class Input:
    state: SessionState
    turn_number: int
    enabled: bool = False


@dataclass(frozen=True, repr=False)
class Output:
    categories: tuple[str, ...]
    ran: bool

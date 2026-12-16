from dataclasses import dataclass

from backend_logic.sessions.state.contracts import SessionState

from ..contracts import Command, CommandRequest
from .contracts import Executed, Input


@dataclass
class Container:
    input: Input | None = None
    command: Command | None = None
    state: SessionState | None = None
    turn_number: int | None = None
    operation_id: str | None = None
    request: CommandRequest | None = None
    output: Executed | None = None

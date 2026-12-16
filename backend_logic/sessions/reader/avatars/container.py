from dataclasses import dataclass

from backend_logic.world.characters.contracts import ActorId

from ...state.contracts import SessionState
from .contracts import Input, Portrait


@dataclass(repr=False)
class Container:
    input: Input | None = None
    state: SessionState | None = None
    eligible: tuple[ActorId, ...] | None = None
    portraits: tuple[Portrait, ...] | None = None

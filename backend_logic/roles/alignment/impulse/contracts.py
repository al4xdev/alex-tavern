from dataclasses import dataclass
from typing import Literal

from backend_logic.sessions.state.contracts import SessionState
from backend_logic.world.characters.contracts import ActorId

type ImpulseKey = Literal["bold", "cautious", "warm", "hostile", "urgent", "defiant", "none"]

AGENT = "alignment:impulse"
SCHEMA_NAME = "alignment_impulse"


@dataclass(frozen=True, repr=False)
class Input:
    state: SessionState
    character_id: ActorId
    turn_number: int
    roteiro_enabled: bool = False
    alignment_enabled: bool = False


@dataclass(frozen=True, repr=False)
class Output:
    key: ImpulseKey
    rendered: str

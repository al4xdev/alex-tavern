from dataclasses import dataclass
from typing import Literal

from backend_logic.roles.director.physical.capture.contracts import PhysicalContext
from backend_logic.roles.director.planning.decisions.capture.contracts import DecisionContext
from backend_logic.runtime.config.providers.contracts import TokenCount
from backend_logic.sessions.state.contracts import SessionState
from backend_logic.world.characters.contracts import ActorId


@dataclass(frozen=True, repr=False)
class Input:
    state: SessionState
    step: int
    forced_speaker: ActorId | Literal["Narrator"] | None
    hint: str
    hint_is_control: bool
    front_id: str | None
    selected_event_ids: tuple[str, ...]
    physical_context: PhysicalContext
    decision_context: DecisionContext
    output_tokens: TokenCount

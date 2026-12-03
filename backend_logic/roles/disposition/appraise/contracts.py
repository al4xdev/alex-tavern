from dataclasses import dataclass
from typing import Literal

from backend_logic.sessions.state.contracts import SessionState
from backend_logic.world.characters.contracts import ActorId

type Axis = Literal["trust", "warmth"]
type Direction = Literal["up", "down"]
type Intensity = Literal["slight", "strong"]

AGENT = "disposition:appraisal"
SCHEMA_NAME = "relationship_appraisal"
DEFAULT_BASELINE = 0.5
DEFAULT_GRAVITY = 0.25


@dataclass(frozen=True, repr=False)
class RelationshipDelta:
    observer: ActorId
    target: ActorId
    axis: Axis
    direction: Direction
    intensity: Intensity
    evidence: str = ""

    @property
    def signed_amount(self) -> float:
        magnitude = 0.10 if self.intensity == "slight" else 0.22
        return magnitude if self.direction == "up" else -magnitude


@dataclass(frozen=True, repr=False)
class Input:
    state: SessionState
    turn_number: int
    enabled: bool = False


@dataclass(frozen=True, repr=False)
class Output:
    applied_deltas: tuple[RelationshipDelta, ...]
    ran: bool

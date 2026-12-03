from dataclasses import dataclass, field

from backend_logic.world.characters.contracts import ActorId

from ..capture.contracts import DecisionContext
from .contracts import DecisionEnvelope, PublicDecision


@dataclass
class Container:
    input: DecisionContext | None = None
    names: dict[ActorId, str] = field(default_factory=dict)
    events: dict[str, str] = field(default_factory=dict)
    pending: list[PublicDecision] = field(default_factory=list)
    envelope: DecisionEnvelope | None = None
    indexed: bool = False
    projected: bool = False
    lines: tuple[str, str] | None = None

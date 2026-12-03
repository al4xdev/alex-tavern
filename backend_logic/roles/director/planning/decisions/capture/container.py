from dataclasses import dataclass

from backend_logic.roles.director.references.capture.contracts import References
from backend_logic.world.characters.contracts import ActorId
from backend_logic.world.fronts.contracts import NarrativeFront

from .contracts import CapturedDecision, DecisionContext, Input


@dataclass
class Container:
    input: Input | None = None
    graph_checked: bool = False
    references: References | None = None
    owner: NarrativeFront | None = None
    allowed: tuple[ActorId, ...] = ()
    pending: tuple[CapturedDecision, ...] = ()
    decision_keys: tuple[tuple[ActorId, str], ...] = ()
    context: DecisionContext | None = None

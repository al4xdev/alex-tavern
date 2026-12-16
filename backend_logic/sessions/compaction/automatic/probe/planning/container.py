from dataclasses import dataclass, field

from backend_logic.roles.director.planning.contracts import PlanningContext
from backend_logic.sessions.turn.draft.contracts import InputDraft
from backend_logic.world.characters.contracts import ActorId


@dataclass
class Container:
    input: InputDraft | None = None
    actor: ActorId | None = None
    actor_selected: bool = False
    matches: list[str] = field(default_factory=list)
    front: str | None = None
    front_selected: bool = False
    planning: PlanningContext | None = None

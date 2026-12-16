from dataclasses import dataclass

from backend_logic.world.characters.contracts import ActorId, Character
from backend_logic.world.direction.contracts import Direction
from backend_logic.world.fronts.contracts import FrontState


@dataclass(frozen=True, repr=False)
class Input:
    """Caller supplies admitted graph/cast/physical conditions and selected focus.

    This private direction projection is not world admission or a complete prompt.
    No shared beat pool, human ownership or canonical ID fallback is permitted.
    """

    direction: Direction | None
    front_state: FrontState
    characters: dict[ActorId, Character]
    front_id: str | None

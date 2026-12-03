from dataclasses import dataclass

from backend_logic.world.characters.contracts import ActorId
from backend_logic.world.perception.scope.contracts import ProposedEvent, ScopedEvent

from .contracts import Input


@dataclass(repr=False)
class Container:
    input: Input | None = None
    names: dict[ActorId, str] | None = None
    public_to_id: dict[str, ActorId] | None = None
    present: set[ActorId] | None = None
    proposals: tuple[ProposedEvent, ...] | None = None
    scoped: tuple[ScopedEvent, ...] | None = None

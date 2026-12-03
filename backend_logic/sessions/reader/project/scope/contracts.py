from dataclasses import dataclass

from backend_logic.world.characters.contracts import ActorId
from backend_logic.world.characters.perspective import PersonView


@dataclass(repr=False)
class Identities:
    canonical_names: dict[ActorId, str]
    people: dict[ActorId, PersonView]
    viewer_id: ActorId
    viewer_zone: str | None
    present: list[ActorId]

from dataclasses import dataclass

from backend_logic.world.characters.contracts import ActorId
from backend_logic.world.characters.perspective import PersonView
from backend_logic.world.scene.audience.contracts import Audience

from .contracts import Input, Stance, View


@dataclass(repr=False)
class Container:
    input: Input | None = None
    names: dict[ActorId, str] | None = None
    people: dict[ActorId, PersonView] | None = None
    others: list[ActorId] | None = None
    audience: Audience | None = None
    labels: dict[ActorId, str] | None = None
    stances: tuple[Stance, ...] | None = None
    view: View | None = None
